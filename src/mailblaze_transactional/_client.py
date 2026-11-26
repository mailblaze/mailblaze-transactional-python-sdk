"""The synchronous client."""

from __future__ import annotations

import builtins
import logging
import ssl
import time
from collections.abc import Callable, Mapping
from types import TracebackType
from typing import Final, TypeVar

from . import _core, _parse
from ._email import Email
from ._validation import is_instance
from .errors import (
    ApiError,
    ConfigurationError,
    MailBlazeError,
    TransportError,
    UnconfirmedSendError,
)
from .models import EmailPage, EmailRecord, SendResult, StoredAttachment
from .transport import HttpResponse, StdlibTransport, Transport

__all__ = ["Client", "Emails"]

DEFAULT_BASE_URL: Final = _core.DEFAULT_BASE_URL
DEFAULT_TIMEOUT: Final = _core.DEFAULT_TIMEOUT

_T = TypeVar("_T")


def _has_transport_methods(transport: object) -> bool:
    # A structural check, so duck-typed transports, instance attributes and mocks are accepted.
    return callable(getattr(transport, "send", None)) and callable(
        getattr(transport, "close", None)
    )


logger = logging.getLogger("mailblaze_transactional")

_Request = Callable[
    [str, str, Mapping[str, object] | None, Mapping[str, int] | None], dict[str, object]
]


class Client:
    """A client for the Mail Blaze transactional API.

    Args:
        api_key: Your Mail Blaze public API key. It is sent as the raw ``Authorization`` header
            and nowhere else. The client does not read environment variables.
        base_url: The API base URL. It must be ``https://``.
        timeout: Seconds allowed for each request, from 0 to 120. Defaults to 10. Raise it for
            large attachments.
        get_retry_limit: How many times a GET is retried after a connection failure, HTTP 500,
            502, 503 or 504, or an unreadable body (0 to 5, default 2). A send is never retried.
        retry_delay_ms: The delay before each retry, multiplied by the attempt number
            (0 to 5000, default 200).
        allow_http: Allow an ``http://`` base URL for a local development host such as
            ``localhost``. Public hosts always use HTTPS.
        ssl_context: An ``ssl.SSLContext`` for the built-in transport, for example with a custom
            CA bundle. It must verify certificates and host names.
        transport: A custom :class:`~mailblaze_transactional.transport.Transport`.

    Raises:
        ConfigurationError: An option is invalid.

    Use the client as a context manager, or call :meth:`close`, to release its connections.
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        get_retry_limit: int = 2,
        retry_delay_ms: int = 200,
        allow_http: bool = False,
        ssl_context: ssl.SSLContext | None = None,
        transport: Transport | None = None,
    ) -> None:
        self._settings = _core.make_settings(
            api_key,
            base_url=base_url,
            timeout=timeout,
            get_retry_limit=get_retry_limit,
            retry_delay_ms=retry_delay_ms,
            allow_http=allow_http,
        )
        if transport is not None and ssl_context is not None:
            raise ConfigurationError(
                "ssl_context applies only to the built-in transport. Configure TLS on the "
                "custom transport instead."
            )
        if ssl_context is not None:
            _core.check_ssl_context(ssl_context)
        if transport is not None and not _has_transport_methods(transport):
            raise ConfigurationError("transport must have send() and close() methods")
        self._transport: Transport = (
            transport if transport is not None else StdlibTransport(ssl_context=ssl_context)
        )
        self._emails = Emails(self._request)

    @property
    def emails(self) -> Emails:
        """Send, list and fetch transactional emails."""
        return self._emails

    @property
    def base_url(self) -> str:
        return self._settings.base_url

    def close(self) -> None:
        """Close idle connections. The client can still be used afterwards."""
        self._transport.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Client(base_url={self._settings.base_url!r})"

    def __reduce__(self) -> tuple[object, ...]:
        raise TypeError("The Mail Blaze client cannot be pickled because it holds the API key")

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
        query: Mapping[str, int] | None = None,
    ) -> dict[str, object]:
        settings = self._settings
        attempts = settings.get_retry_limit + 1 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            logger.debug(
                "Mail Blaze transactional API request",
                extra={"method": method, "path": path, "attempt": attempt},
            )
            request = _core.build_request(settings, method, path, body, query)
            response: HttpResponse | None = None
            error: TransportError | None = None
            try:
                response = self._transport.send(request)
            except Exception as exc:  # noqa: BLE001 - every transport failure is wrapped
                error = _core.wrap_transport_error(exc, settings.api_key)
                logger.info(
                    "Mail Blaze transactional API transport failure (%s)",
                    error.reason,
                    extra={"method": method, "path": path, "reason": error.reason},
                )
            del request
            if response is not None:
                logger.debug(
                    "Mail Blaze transactional API response",
                    extra={"method": method, "path": path, "status": response.status},
                )
            outcome = _core.interpret(settings, method, attempt, attempts, response, error)
            # Drop the response first, so the traceback holds no frame with the server's payload.
            del response, error
            if isinstance(outcome, MailBlazeError):
                raise outcome
            if isinstance(outcome, _core.Retry):
                delay = _core.retry_delay_seconds(settings, attempt)
                if delay > 0:
                    time.sleep(delay)
                continue
            return outcome
        raise TransportError(  # pragma: no cover - the loop always returns or raises
            "The Mail Blaze API request could not be completed (unknown)", reason="unknown"
        )


class Emails:
    """Transactional email endpoints. Use ``client.emails``."""

    MIN_PER_PAGE: Final = _core.MIN_PER_PAGE
    MAX_PER_PAGE: Final = _core.MAX_PER_PAGE

    def __init__(self, request: _Request) -> None:
        self._request = request

    def __repr__(self) -> str:
        return "Emails()"

    def send(self, email: Email) -> SendResult:
        """Send an email. Success means accepted and queued, not delivered.

        The request is never retried. After a :class:`TransportError` or an
        :class:`UnconfirmedSendError`, check :meth:`list` or :meth:`get` before sending again.
        """
        if not is_instance(email, Email):
            raise TypeError("send() takes an Email")
        payload = self._request("POST", "/transactional", email.to_request_body(), None)
        try:
            return _parse.send_result(payload)
        except ApiError:
            pass
        # Raised outside the except block and after dropping the payload, so no frame of the
        # traceback holds the server's response.
        del payload
        raise UnconfirmedSendError(
            "The Mail Blaze API accepted the request, but the response could not be read. "
            "The email may already have been accepted. Check the list before sending it again."
        )

    def list(self, page: int = 1, per_page: int = 10) -> EmailPage:
        """List sent emails, newest first. ``per_page`` is clamped to 10-50."""
        query = _core.list_query(page, per_page)
        return _parsed(_parse.email_page, self._request("GET", "/transactional", None, query))

    def get(self, email_uid: str) -> EmailRecord:
        """Fetch one sent email, including its body and plain text."""
        uid = _core.check_uid(email_uid)
        return _parsed(
            _parse.email_record, self._request("GET", f"/transactional/{uid}", None, None)
        )

    def attachments(self, email_uid: str) -> builtins.list[StoredAttachment]:
        """Fetch the files stored with a sent email. Returns an empty list when there are none."""
        uid = _core.check_uid(email_uid)
        return _parsed(
            _parse.stored_attachments,
            self._request("GET", f"/transactional/attachments/{uid}", None, None),
        )


def _parsed(parse: Callable[[dict[str, object]], _T], payload: dict[str, object]) -> _T:
    """Parse a response. On failure, raise without the frames that hold the payload."""
    try:
        return parse(payload)
    except ApiError as caught:
        error = caught
    del payload
    raise error.with_traceback(None)
