"""Exceptions raised by the client.

Every error from the API, the network or the email builder is a :class:`MailBlazeError`.
:class:`ConfigurationError` is the exception: it is raised when a client is created with bad
options, and it subclasses :class:`ValueError` instead.

Messages never contain the API key.
"""

from __future__ import annotations

from typing import Literal

__all__ = [
    "ApiError",
    "AuthenticationError",
    "ConfigurationError",
    "DomainNotVerifiedError",
    "MailBlazeError",
    "NotFoundError",
    "QuotaError",
    "SendFailedError",
    "TransportError",
    "TransportErrorReason",
    "UnconfirmedSendError",
    "ValidationError",
]

TransportErrorReason = Literal["timeout", "dns", "tls", "connect", "client", "response", "unknown"]


class ConfigurationError(ValueError):
    """The client was created with an invalid option. Raised by the constructor."""


class MailBlazeError(Exception):
    """Base class for API, transport and validation errors.

    Attributes:
        http_status: The HTTP status, or ``None`` when no response was received or the
            builder rejected the input.
        error_code: The Mail Blaze code in ``NNN.NNN`` form, such as ``"150.010"``, or ``None``.
        error_message: The API's error text with the API key removed, at most 500 bytes.
    """

    http_status: int | None
    error_code: str | None
    error_message: str | None

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.error_code = _public_code(error_code)
        self.error_message = error_message

    @property
    def message(self) -> str:
        return str(self.args[0]) if self.args else ""

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}({self.message!r}, http_status={self.http_status!r}, "
            f"error_code={self.error_code!r})"
        )

    def __reduce__(self) -> tuple[object, ...]:
        return (
            _rebuild,
            (type(self), self.message, self.http_status, self.error_code, self.error_message, None),
        )


class ApiError(MailBlazeError):
    """The API returned an error that has no more specific class, or an unreadable response.

    Includes HTTP 429 and 5xx responses, and ``150.008`` (the list could not be loaded).
    """


class AuthenticationError(MailBlazeError):
    """The API key was rejected, or sending is turned off for the account (``150.001``)."""


class QuotaError(MailBlazeError):
    """The account does not have enough credits (``150.015``)."""


class DomainNotVerifiedError(MailBlazeError):
    """The from address is not on a verified domain (``150.010``)."""


class ValidationError(MailBlazeError):
    """The input was rejected, either by the builder before any request or by the API."""


class NotFoundError(MailBlazeError):
    """The email or template does not exist (HTTP 404, ``150.009`` or ``150.013``)."""


class SendFailedError(MailBlazeError):
    """The API could not queue the email (``150.007`` or ``150.016``)."""


class TransportError(MailBlazeError):
    """The request did not complete, or its response could not be read.

    ``reason`` is one of ``timeout``, ``dns``, ``tls``, ``connect``, ``client``, ``response`` or
    ``unknown``. A GET is safe to retry. A send may or may not have reached the API, so check the
    list before sending the same email again.

    A custom transport raises this error with ``reason="response"`` and ``http_status`` set when
    it received a status line but could not read the body.
    """

    reason: TransportErrorReason

    def __init__(
        self,
        message: str,
        *,
        reason: TransportErrorReason | str = "unknown",
        http_status: int | None = None,
    ) -> None:
        super().__init__(message, http_status=http_status)
        self.reason = _reason(reason)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}({self.message!r}, reason={self.reason!r}, "
            f"http_status={self.http_status!r})"
        )

    def __reduce__(self) -> tuple[object, ...]:
        return (
            _rebuild,
            (type(self), self.message, self.http_status, None, None, self.reason),
        )


class UnconfirmedSendError(TransportError):
    """A send returned HTTP 2xx, but the response could not be read.

    The email may already have been accepted. Check the list before sending it again.
    """

    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message, reason="response", http_status=http_status)


def _reason(value: str) -> TransportErrorReason:
    if value == "timeout":
        return "timeout"
    if value == "dns":
        return "dns"
    if value == "tls":
        return "tls"
    if value == "connect":
        return "connect"
    if value == "client":
        return "client"
    if value == "response":
        return "response"
    return "unknown"


def _public_code(code: str | None) -> str | None:
    if code is None or len(code) != 7:
        return None
    head, dot, tail = code[:3], code[3], code[4:]
    if dot != "." or not (head.isascii() and head.isdigit() and tail.isascii() and tail.isdigit()):
        return None
    return code


def _rebuild(
    cls: type[MailBlazeError],
    message: str,
    http_status: int | None,
    error_code: str | None,
    error_message: str | None,
    reason: str | None,
) -> MailBlazeError:
    error = cls.__new__(cls)
    Exception.__init__(error, message)
    error.http_status = http_status
    error.error_code = _public_code(error_code)
    error.error_message = error_message
    if isinstance(error, TransportError):
        error.reason = _reason(reason or "unknown")
    return error
