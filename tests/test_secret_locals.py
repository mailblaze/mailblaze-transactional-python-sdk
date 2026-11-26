"""The API key must not be held in the local variables of any frame an exception passes through.

Tools such as ``traceback.TracebackException(capture_locals=True)``, ``pytest --showlocals`` and
error trackers record the locals of every frame, so the plain key must not be in any of them.
(Response bodies are the server's data and are not covered here; a server that echoes the key
in a body is covered by the message redaction tests.)
"""

from __future__ import annotations

import json
import socket
import threading
import traceback
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from _support import API_KEY, SEND_OK, FakeTransport, json_response, simple_email
from mailblaze_transactional import (
    ApiError,
    AuthenticationError,
    Client,
    MailBlazeError,
    TransportError,
    UnconfirmedSendError,
)


def _chain(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend(e for e in (current.__cause__, current.__context__) if e is not None)


_TESTS = str(Path(__file__).parent)


def _assert_key_absent(error: BaseException) -> None:
    """Check every frame outside the tests (whose own locals hold the fake responses)."""
    sdk_frames = 0
    for exc in _chain(error):
        assert API_KEY not in "".join(traceback.format_exception_only(exc))
        walk = [
            (frame, line)
            for frame, line in traceback.walk_tb(exc.__traceback__)
            if not frame.f_code.co_filename.startswith(_TESTS)
        ]
        rendered = "".join(traceback.StackSummary.extract(iter(walk), capture_locals=True).format())
        assert API_KEY not in rendered
        for frame, _ in walk:
            if "mailblaze_transactional" in frame.f_code.co_filename:
                sdk_frames += 1
            for name, value in frame.f_locals.items():
                assert not (isinstance(value, str) and API_KEY in value), name
                assert API_KEY not in repr(value), name
    assert sdk_frames > 0  # the walk reached the SDK's frames


def _client(transport: FakeTransport) -> Client:
    return Client(API_KEY, transport=transport, get_retry_limit=1, retry_delay_ms=0)


def test_api_errors() -> None:
    transport = FakeTransport().queue(
        json_response(401, {"status": "error", "error": "Invalid API key"})
    )
    with pytest.raises(AuthenticationError) as caught:
        _client(transport).emails.send(simple_email())
    _assert_key_absent(caught.value)


@pytest.mark.parametrize("status", [400, 429, 500, 503])
def test_status_errors_after_retries(status: int) -> None:
    payload = {"status": "error", "error": "Something went wrong"}
    transport = FakeTransport().queue(
        json_response(status, payload), json_response(status, payload)
    )
    with pytest.raises(MailBlazeError) as caught:
        _client(transport).emails.list()
    _assert_key_absent(caught.value)


def test_unreadable_responses() -> None:
    transport = FakeTransport().queue(json_response(502, "not an object"))
    with pytest.raises(ApiError) as caught:
        _client(transport).emails.send(simple_email())
    _assert_key_absent(caught.value)


def test_unconfirmed_sends() -> None:
    from mailblaze_transactional import HttpResponse

    transport = FakeTransport().queue(HttpResponse(status=200, body=b"{oops"))
    with pytest.raises(UnconfirmedSendError) as caught:
        _client(transport).emails.send(simple_email())
    _assert_key_absent(caught.value)


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError(f"proxy said {API_KEY}"),
        TimeoutError("slow"),
        TransportError(f"custom {API_KEY}", reason="connect"),
    ],
)
def test_custom_transport_failures(failure: Exception) -> None:
    transport = FakeTransport().queue(failure, failure)
    with pytest.raises(TransportError) as caught:
        _client(transport).emails.list()
    _assert_key_absent(caught.value)


def test_successful_calls_still_send_the_key() -> None:
    transport = FakeTransport().queue(json_response(201, SEND_OK))
    _client(transport).emails.send(simple_email())
    assert transport.requests[0].all_headers()["Authorization"] == API_KEY


# ------------------------------------------------------------------ built-in transport


def test_stdlib_connection_refused() -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    client = Client(API_KEY, base_url=f"http://127.0.0.1:{port}", allow_http=True)
    with pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.reason == "connect"
    assert caught.value.__context__ is None
    _assert_key_absent(caught.value)


def test_stdlib_failures_after_the_request_was_sent() -> None:
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps(SEND_OK).encode()
            self.send_response(201)
            self.send_header("Content-Length", str(len(body) + 10))
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def log_message(self, format: str, *args: object) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/api"
        with (
            Client(API_KEY, base_url=url, allow_http=True) as client,
            pytest.raises(UnconfirmedSendError) as caught,
        ):
            client.emails.send(simple_email())
    finally:
        httpd.shutdown()
        httpd.server_close()
    _assert_key_absent(caught.value)


# ------------------------------------------------------- server payloads that echo the key


@pytest.mark.parametrize(
    ("method", "status", "payload"),
    [
        ("send", 401, {"status": "error", "error": f"Bad key {API_KEY}"}),
        ("send", 422, {"status": "error", "error": "Invalid", "echo": API_KEY}),
        ("list", 500, {"status": "error", "error": f"echo {API_KEY}"}),
        ("list", 200, {"status": "error", "error": f"echo {API_KEY}"}),
        ("send", 200, {"status": "success", "code": "000.000", "warning": API_KEY}),
        ("list", 200, {"status": "success", "code": "000.000", "data": API_KEY}),
        ("get", 200, {"status": "success", "code": "000.000", "data": [API_KEY]}),
        ("attachments", 200, {"status": "success", "code": "000.000", "data": API_KEY}),
    ],
)
def test_payloads_that_echo_the_key_are_not_kept_in_frames(
    method: str, status: int, payload: dict[str, object]
) -> None:
    transport = FakeTransport().queue(
        json_response(status, payload), json_response(status, payload)
    )
    client = _client(transport)
    calls: dict[str, Callable[[], object]] = {
        "send": lambda: client.emails.send(simple_email()),
        "list": client.emails.list,
        "get": lambda: client.emails.get("uid1"),
        "attachments": lambda: client.emails.attachments("uid1"),
    }
    with pytest.raises(MailBlazeError) as caught:
        calls[method]()
    _assert_key_absent(caught.value)
