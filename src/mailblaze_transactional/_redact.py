"""Hold the API key and remove it from text."""

from __future__ import annotations

from urllib.parse import quote

REDACTED = "[redacted]"


class Secret:
    """Holds the API key. Its repr is redacted and it cannot be pickled.

    The key is only revealed by :func:`redact` and when a transport builds the final request
    headers, so the plain key is not left in the frames of an exception the client raises.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = str.__str__(value)

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('[redacted]')"

    def __reduce__(self) -> tuple[object, ...]:
        raise TypeError("The Mail Blaze API key cannot be pickled")


def redact(value: str, secret: Secret | None) -> str:
    if secret is None or not secret.reveal():
        return value
    value = value.replace(secret.reveal(), REDACTED)
    encoded = quote(secret.reveal(), safe="")
    if encoded != secret.reveal():
        value = value.replace(encoded, REDACTED)
    return value


def truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")
