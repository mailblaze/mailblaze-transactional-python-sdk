"""Request building and response handling with no I/O.

The client loop calls :func:`build_request`, hands the request to a transport, then passes the
result to :func:`interpret`. Keeping these steps free of I/O lets any client share them.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, cast
from urllib.parse import urlencode, urlsplit

from . import _redact
from ._cause import RedactedError
from ._redact import Secret
from ._validation import has_type, is_a, is_instance
from ._version import __version__
from .errors import (
    ApiError,
    AuthenticationError,
    ConfigurationError,
    DomainNotVerifiedError,
    MailBlazeError,
    NotFoundError,
    QuotaError,
    SendFailedError,
    TransportError,
    UnconfirmedSendError,
    ValidationError,
)
from .transport import MAX_RESPONSE_BYTES, HttpRequest, HttpResponse, classify

DEFAULT_BASE_URL: Final = "https://control.mailblaze.com/api"
DEFAULT_TIMEOUT: Final = 10.0
MAX_TIMEOUT: Final = 120.0
MIN_PER_PAGE: Final = 10
MAX_PER_PAGE: Final = 50
USER_AGENT: Final = f"mailblaze-transactional-python-sdk/{__version__}"

_RETRYABLE_GET_STATUSES: Final = frozenset((500, 502, 503, 504))
_ERROR_MESSAGE_MAX_BYTES: Final = 500
_UNEXPECTED_RESPONSE: Final = "The Mail Blaze API returned an unexpected response"
_API_KEY = re.compile(r"[\x21-\x7E]+\Z", re.ASCII)
_UID = re.compile(r"[A-Za-z0-9_-]+\Z", re.ASCII)
_HOST_LABELS = re.compile(
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*\Z",
    re.ASCII,
)
_NUMERIC_LABEL = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)\Z", re.ASCII | re.IGNORECASE)
_LOCAL_HTTP_HOSTS: Final = frozenset(("localhost", "127.0.0.1", "::1", "host.docker.internal"))


@dataclass(frozen=True, slots=True)
class Settings:
    api_key: Secret
    base_url: str
    timeout: float
    get_retry_limit: int
    retry_delay_ms: int


class Retry:
    """Returned by :func:`interpret` when a GET should be tried again."""


RETRY: Final = Retry()


def make_settings(
    api_key: str,
    *,
    base_url: str,
    timeout: float,
    get_retry_limit: int,
    retry_delay_ms: int,
    allow_http: bool,
) -> Settings:
    if not is_a(api_key, str):
        raise ConfigurationError("API key must not be empty")
    api_key = str.__str__(api_key)
    if api_key.strip() == "":
        raise ConfigurationError("API key must not be empty")
    if _API_KEY.match(api_key) is None:
        raise ConfigurationError(
            "API key must be printable ASCII without spaces or control characters"
        )
    seconds = _plain_number(timeout)
    if seconds is None or not math.isfinite(seconds) or seconds <= 0 or seconds > MAX_TIMEOUT:
        raise ConfigurationError("timeout must be greater than zero and no more than 120 seconds")
    retries = _plain_int(get_retry_limit)
    delay = _plain_int(retry_delay_ms)
    if retries is None or delay is None or not 0 <= retries <= 5 or not 0 <= delay <= 5000:
        raise ConfigurationError(
            "get_retry_limit must be from 0 to 5 and retry_delay_ms must be from 0 to 5000"
        )
    return Settings(
        api_key=Secret(api_key),
        base_url=normalize_base_url(base_url, allow_http=allow_http),
        timeout=seconds,
        get_retry_limit=retries,
        retry_delay_ms=delay,
    )


def _plain_int(value: object) -> int | None:
    """The value as a plain int, or None. Subclass methods are not used, and bool is rejected."""
    if is_a(value, bool) or not has_type(value, int):
        return None
    return int.__index__(value)


def _plain_number(value: object) -> float | None:
    """The value as a plain float, or None. Subclass methods are not used, and bool is rejected."""
    if has_type(value, float):
        return float.__float__(value)
    number = _plain_int(value)
    return None if number is None else float(number)


def check_ssl_context(context: ssl.SSLContext) -> None:
    if not is_instance(context, ssl.SSLContext):
        raise ConfigurationError("ssl_context must be an ssl.SSLContext")
    if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
        raise ConfigurationError(
            "ssl_context must verify certificates and host names "
            "(verify_mode=CERT_REQUIRED, check_hostname=True)"
        )


def normalize_base_url(base_url: str, *, allow_http: bool) -> str:
    if not is_a(base_url, str):
        raise ConfigurationError("Base URL must be an https URL")
    url = str.__str__(base_url).strip(" ").rstrip("/")
    if any(ord(char) < 0x21 or ord(char) > 0x7E for char in url):
        raise ConfigurationError("Base URL must be an https URL")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError:
        raise ConfigurationError("Base URL must be an https URL") from None
    scheme = parts.scheme.lower()
    if host == "" or scheme not in ("https", "http") or parts.fragment or "#" in url:
        raise ConfigurationError("Base URL must be an https URL")
    if parts.username is not None or parts.password is not None or parts.query or "?" in url:
        raise ConfigurationError("Base URL must not contain credentials or a query string")
    if not _acceptable_host(host):
        raise ConfigurationError(
            "Base URL host must be a hostname, a public IP address, or loopback. Private, "
            "link-local, reserved, and non-standard numeric IP hosts are rejected"
        )
    if scheme == "http" and (not allow_http or not _local_http_host(host)):
        raise ConfigurationError(
            "HTTP is only allowed for a local development host when allow_http is True"
        )
    return url


def _acceptable_host(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if str(ip) in ("127.0.0.1", "::1"):
            return True
        return ip.is_global and not ip.is_multicast
    labels = host.rstrip(".").split(".")
    # A hostname whose last label is numeric is an IP address in another notation, such as
    # 0x7f.1, 2130706433, 127.1 or 0177.0.0.1. No public top-level domain is numeric.
    if _NUMERIC_LABEL.match(labels[-1]):
        return False
    return _HOST_LABELS.match(host) is not None


def _local_http_host(host: str) -> bool:
    host = host.lower()
    return host in _LOCAL_HTTP_HOSTS or host.endswith(".local")


def check_uid(email_uid: str) -> str:
    if not is_a(email_uid, str) or _UID.match(email_uid) is None:
        raise ValidationError("email uid is invalid")
    # A str subclass could format differently from the text that was checked.
    return str.__str__(email_uid)


def list_query(page: int, per_page: int) -> dict[str, int]:
    # int.__index__ gives a plain int, so a subclass's __str__, __format__ or comparison
    # methods never affect the range check or the URL.
    plain_page = _plain_int(page)
    if plain_page is None or not 1 <= plain_page <= 2**63 - 1:
        raise ValidationError("page must be at least 1")
    plain_per_page = _plain_int(per_page)
    if plain_per_page is None:
        raise ValidationError("per_page must be an integer")
    page, per_page = plain_page, plain_per_page
    # The API returns 10 records for a smaller value and 50 for a larger one.
    return {"page": page, "per_page": max(MIN_PER_PAGE, min(MAX_PER_PAGE, per_page))}


def encode_json(body: Mapping[str, object]) -> bytes:
    try:
        return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
    except (TypeError, ValueError):
        raise ValidationError("The request payload could not be encoded as JSON") from None


def build_request(
    settings: Settings,
    method: str,
    path: str,
    body: Mapping[str, object] | None = None,
    query: Mapping[str, int] | None = None,
) -> HttpRequest:
    url = settings.base_url + "/" + path.lstrip("/")
    if query:
        url += "?" + urlencode(query)
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    payload: bytes | None = None
    if body is not None:
        payload = encode_json(body)
        # Exactly application/json: the API only parses JSON on an exact match.
        headers["Content-Type"] = "application/json"
    # The key travels as a Secret. The transport adds the Authorization header itself, with
    # HttpRequest.all_headers(), so no SDK frame holds the plain key.
    return HttpRequest(
        method=method,
        url=url,
        headers=headers,
        body=payload,
        timeout=settings.timeout,
        api_key=settings.api_key,
    )


def wrap_transport_error(error: Exception, secret: Secret) -> TransportError:
    """Turn anything a transport raised into a TransportError with the key removed."""
    if isinstance(error, TransportError):
        wrapped = TransportError(
            _redact.redact(error.message, secret),
            reason=error.reason,
            http_status=error.http_status,
        )
        cause = error.__cause__
        if cause is not None:
            wrapped.__cause__ = RedactedError(_redact.redact(str(cause), secret))
        wrapped.__suppress_context__ = True
        return wrapped
    reason = classify(error)
    wrapped = TransportError(
        f"The Mail Blaze API request could not be completed ({reason})", reason=reason
    )
    wrapped.__cause__ = RedactedError(_redact.redact(f"{type(error).__name__}: {error}", secret))
    wrapped.__suppress_context__ = True
    return wrapped


def decode_object(raw: bytes) -> dict[str, object]:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        decoded: object = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ApiError("The Mail Blaze API returned invalid JSON") from None
    if not isinstance(decoded, dict):
        raise ApiError("The Mail Blaze API returned invalid JSON")
    return cast("dict[str, object]", decoded)


def _reject_constant(name: str) -> object:
    raise ValueError(name)


def map_error(status: int, payload: Mapping[str, object], secret: Secret) -> MailBlazeError:
    raw_code = payload.get("code")
    code = raw_code if isinstance(raw_code, str) and _is_code(raw_code) else None
    raw_error = payload.get("error")
    error = raw_error if isinstance(raw_error, str) else "The Mail Blaze API request failed"
    error = _redact.truncate_utf8(_redact.redact(error, secret), _ERROR_MESSAGE_MAX_BYTES)
    message = error if code is None else f"{error} ({code})"

    cls: type[MailBlazeError]
    # 150.001: sending is turned off for the account. Not a credit problem.
    if (
        code == "150.001"
        or (code is None and status in (401, 403))
        or (code is None and status == 400 and "invalid api key" in error.lower())
    ):
        cls = AuthenticationError
    elif code == "150.015":
        cls = QuotaError
    elif code == "150.010":
        cls = DomainNotVerifiedError
    elif code in (
        "100.001",
        "150.002",
        "150.003",
        "150.004",
        "150.005",
        "150.006",
        "150.011",
        "150.012",
        "150.014",
    ):
        cls = ValidationError
    elif code in ("150.009", "150.013"):
        cls = NotFoundError
    elif code in ("150.007", "150.016"):
        cls = SendFailedError
    elif code == "150.008":
        # The list could not be loaded: a server-side failure whatever the HTTP status.
        cls = ApiError
    elif status in (401, 403):
        cls = AuthenticationError
    elif status == 404:
        cls = NotFoundError
    elif status in (400, 422):
        cls = ValidationError
    else:
        cls = ApiError
    return cls(message, http_status=status, error_code=code, error_message=error)


def _is_code(code: str) -> bool:
    return re.fullmatch(r"[0-9]{3}\.[0-9]{3}", code, re.ASCII) is not None


def unconfirmed(status: int) -> UnconfirmedSendError:
    return UnconfirmedSendError(
        f"The Mail Blaze API returned HTTP {status}, but the response could not be read. The "
        "email may already have been accepted. Check the list before sending it again.",
        http_status=status,
    )


def interpret(
    settings: Settings,
    method: str,
    attempt: int,
    attempts: int,
    response: HttpResponse | None,
    error: TransportError | None,
) -> dict[str, object] | Retry | MailBlazeError:
    """Decide what one attempt means: a decoded body, a retry, or an error to raise.

    Errors are returned, not raised, so the caller can drop its reference to the response
    before raising: no frame of the traceback then holds the server's payload.
    """
    secret = settings.api_key
    is_get = method == "GET"
    can_retry = is_get and attempt < attempts

    if error is not None or response is None:
        failure = error or TransportError(
            "The Mail Blaze API request could not be completed (unknown)", reason="unknown"
        )
        if failure.http_status is None:
            if can_retry:
                return RETRY
            return failure
        return _unreadable(failure, failure.http_status, method, can_retry, secret)

    status = response.status
    if is_a(status, bool) or not is_a(status, int) or not 100 <= status <= 599:
        return TransportError(
            "The Mail Blaze API request could not be completed (response)", reason="response"
        )
    if len(response.body) > MAX_RESPONSE_BYTES:
        failure = TransportError(
            "The Mail Blaze API request could not be completed (response)",
            reason="response",
            http_status=status,
        )
        return _unreadable(failure, status, method, can_retry, secret)
    if 300 <= status < 400:
        return ApiError("The Mail Blaze API returned an unexpected redirect", http_status=status)
    if can_retry and status in _RETRYABLE_GET_STATUSES:
        return RETRY

    try:
        decoded = decode_object(response.body)
    except ApiError:
        if method == "POST" and 200 <= status < 300:
            return unconfirmed(status)
        # An empty or truncated body is treated like a transport failure, so a GET is retried.
        if can_retry and _retryable_get_status(status):
            return RETRY
        return map_error(status, {"error": _UNEXPECTED_RESPONSE}, secret)

    if status >= 400 or decoded.get("status") == "error":
        mapped = map_error(status, decoded, secret)
        del decoded
        return mapped
    return decoded


def _unreadable(
    failure: TransportError, status: int, method: str, can_retry: bool, secret: Secret
) -> Retry | MailBlazeError:
    if method == "POST" and 200 <= status < 300:
        return unconfirmed(status)
    if 300 <= status < 400:
        return ApiError("The Mail Blaze API returned an unexpected redirect", http_status=status)
    if can_retry and _retryable_get_status(status):
        return RETRY
    if status >= 400:
        return map_error(status, {"error": _UNEXPECTED_RESPONSE}, secret)
    return failure


def _retryable_get_status(status: int) -> bool:
    return 200 <= status < 300 or status in _RETRYABLE_GET_STATUSES


def retry_delay_seconds(settings: Settings, attempt: int) -> float:
    return settings.retry_delay_ms * attempt / 1000.0
