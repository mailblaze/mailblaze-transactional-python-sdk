"""Remove the API key from text."""

from __future__ import annotations

from urllib.parse import quote

REDACTED = "[redacted]"


def redact(value: str, secret: str | None) -> str:
    if not secret:
        return value
    value = value.replace(secret, REDACTED)
    encoded = quote(secret, safe="")
    if encoded != secret:
        value = value.replace(encoded, REDACTED)
    return value


def truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")
