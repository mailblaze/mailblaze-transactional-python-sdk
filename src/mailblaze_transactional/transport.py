"""The HTTP layer.

The client talks to the API through a :class:`Transport`. The default, :class:`StdlibTransport`,
uses only the standard library. To route requests through your own HTTP stack (for example a
proxy), pass any object with ``send()`` and ``close()`` methods as ``Client(transport=...)``.

A custom transport must:

- verify TLS certificates and never follow redirects, so the API key cannot reach another host;
- apply ``request.timeout``;
- return the status, headers and the whole body, or raise
  :class:`~mailblaze_transactional.TransportError`. When the status line was received but the
  body could not be read, raise it with ``reason="response"`` and ``http_status`` set.

Any other exception is wrapped in a ``TransportError``.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Protocol, runtime_checkable
from urllib.parse import urlsplit

from ._cause import RedactedError
from .errors import TransportError, TransportErrorReason

__all__ = [
    "MAX_RESPONSE_BYTES",
    "HttpRequest",
    "HttpResponse",
    "StdlibTransport",
    "Transport",
]

MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
"""Response bodies larger than this (16 MiB) are rejected."""

_CHUNK: Final = 64 * 1024
_IDLE_SECONDS: Final = 4.0
_MAX_IDLE: Final = 8


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One HTTP request. ``headers`` include ``Authorization``, so the repr hides them."""

    method: str
    url: str
    headers: Mapping[str, str] = field(repr=False)
    body: bytes | None = field(default=None, repr=False)
    timeout: float = 10.0


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """One HTTP response. Header names are lower case."""

    status: int
    headers: Mapping[str, str] = field(default_factory=dict[str, str])
    body: bytes = field(default=b"", repr=False)


@runtime_checkable
class Transport(Protocol):
    """Sends one request and returns its response."""

    def send(self, request: HttpRequest) -> HttpResponse: ...

    def close(self) -> None: ...


class StdlibTransport:
    """The default transport, built on :mod:`http.client`.

    - TLS is verified with ``ssl.create_default_context()`` unless you pass your own verifying
      ``ssl.SSLContext`` (for example with a custom CA bundle).
    - Redirects are never followed. A 3xx response is returned as is and the client raises.
    - Connections are kept alive briefly and reused. The transport is safe to share between
      threads.
    - ``request.timeout`` bounds the whole request, including reading the body.
    - Bodies larger than 16 MiB are rejected.
    - Proxy environment variables are not read.
    """

    def __init__(self, *, ssl_context: ssl.SSLContext | None = None) -> None:
        self._ssl_context = ssl_context if ssl_context is not None else ssl.create_default_context()
        self._lock = threading.Lock()
        self._idle: dict[tuple[str, str, int], list[tuple[float, http.client.HTTPConnection]]] = {}
        self._closed = False

    def __repr__(self) -> str:
        return "StdlibTransport()"

    def send(self, request: HttpRequest) -> HttpResponse:
        parts = urlsplit(request.url)
        scheme = parts.scheme.lower()
        host = parts.hostname or ""
        port = parts.port or (443 if scheme == "https" else 80)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        key = (scheme, host, port)
        deadline = time.monotonic() + request.timeout

        conn = self._checkout(key, request.timeout)
        status: int | None = None
        try:
            conn.request(request.method, target, body=request.body, headers=dict(request.headers))
            # Keep the socket: the connection drops its reference when the server closes it.
            sock = conn.sock
            _set_remaining(sock, deadline)
            response = conn.getresponse()
            status = response.status
            headers = _headers(response)
            body = _read_body(sock, response, headers, deadline)
        except TransportError as error:
            conn.close()
            raise TransportError(str(error), reason=error.reason, http_status=status) from None
        except Exception as error:  # noqa: BLE001 - every failure becomes a TransportError
            conn.close()
            reason = classify(error) if status is None else "response"
            if status is not None and reason == "response" and isinstance(error, TimeoutError):
                reason = "timeout"
            raise TransportError(
                f"The Mail Blaze API request could not be completed ({reason})",
                reason=reason,
                http_status=status,
            ) from RedactedError(f"{type(error).__name__}: {error}")

        if response.will_close:
            conn.close()
        else:
            self._checkin(key, conn)
        return HttpResponse(status=status, headers=headers, body=body)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pools = list(self._idle.values())
            self._idle.clear()
        for pool in pools:
            for _, conn in pool:
                conn.close()

    def _checkout(self, key: tuple[str, str, int], timeout: float) -> http.client.HTTPConnection:
        now = time.monotonic()
        with self._lock:
            pool = self._idle.get(key, [])
            while pool:
                since, conn = pool.pop()
                if now - since < _IDLE_SECONDS:
                    conn.timeout = timeout
                    if conn.sock is not None:
                        conn.sock.settimeout(timeout)
                    return conn
                conn.close()
        scheme, host, port = key
        if scheme == "https":
            return http.client.HTTPSConnection(
                host, port, timeout=timeout, context=self._ssl_context
            )
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def _checkin(self, key: tuple[str, str, int], conn: http.client.HTTPConnection) -> None:
        with self._lock:
            pool = self._idle.setdefault(key, [])
            if self._closed or len(pool) >= _MAX_IDLE:
                conn.close()
                return
            pool.append((time.monotonic(), conn))


def classify(error: BaseException) -> TransportErrorReason:
    """Sort a low-level failure into a short category."""
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, socket.gaierror):
        return "dns"
    if isinstance(error, ssl.SSLError | ssl.CertificateError):
        return "tls"
    if isinstance(error, ConnectionError):
        return "connect"
    if isinstance(error, http.client.HTTPException):
        return "response"
    if isinstance(error, OSError):
        return "connect"
    return "client"


def _headers(response: http.client.HTTPResponse) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name, value in response.getheaders():
        lower = name.lower()
        headers[lower] = f"{headers[lower]}, {value}" if lower in headers else value
    return headers


def _set_remaining(sock: socket.socket | None, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("The request timed out")
    if sock is not None:
        sock.settimeout(remaining)


def _bad_response() -> TransportError:
    return TransportError(
        "The Mail Blaze API request could not be completed (response)", reason="response"
    )


def _read_body(
    sock: socket.socket | None,
    response: http.client.HTTPResponse,
    headers: Mapping[str, str],
    deadline: float,
) -> bytes:
    length = headers.get("content-length")
    if length is not None:
        values = {part.strip() for part in length.split(",")}
        for part in values:
            if not (part.isascii() and part.isdigit()) or int(part) > MAX_RESPONSE_BYTES:
                raise _bad_response()
        if len({int(part) for part in values}) != 1:
            raise _bad_response()
    chunks: list[bytes] = []
    total = 0
    while True:
        _set_remaining(sock, deadline)
        # read1() returns after one read from the socket, so the deadline is checked often.
        chunk = response.read1(_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise _bad_response()
        chunks.append(chunk)
    return b"".join(chunks)
