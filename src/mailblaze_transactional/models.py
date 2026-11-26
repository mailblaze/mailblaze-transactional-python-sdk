"""Responses returned by the client. All are frozen dataclasses."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone, tzinfo

from .errors import ApiError

__all__ = ["EmailPage", "EmailRecord", "EmailSummary", "SendResult", "StoredAttachment"]


@dataclass(frozen=True, slots=True)
class SendResult:
    """The API accepted the email. Accepted means queued, not delivered.

    ``email_uid`` is an opaque id for :meth:`Emails.get` and :meth:`Emails.attachments`.
    """

    email_uid: str
    code: str
    warning: str | None = None


@dataclass(frozen=True, slots=True)
class EmailSummary:
    """One row of :meth:`Emails.list`. It has no body or plain text."""

    email_uid: str
    to_email: str
    subject: str
    status: str


@dataclass(frozen=True, slots=True)
class EmailPage:
    """A page of sent emails. An empty page is a success; check ``records``, not ``code``."""

    records: tuple[EmailSummary, ...]
    code: str
    count: int | None = None
    total_pages: int | None = None
    current_page: int | None = None
    next_page: int | None = None
    prev_page: int | None = None


_OFFSET_FORMATS = (
    re.compile(
        r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?"
        r"(Z|[+-]\d{2}:\d{2})\Z",
        re.ASCII,
    ),
)
_NAIVE_24H = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})\Z", re.ASCII)
_NAIVE_12H = re.compile(
    r"(\d{4})-(\d{2})-(\d{2}) (\d{1,2}):(\d{2}):(\d{2}) ([AaPp][Mm])\Z", re.ASCII
)
_UNIX = re.compile(r"\d{1,12}\Z", re.ASCII)


@dataclass(frozen=True, slots=True)
class EmailRecord:
    """One sent email, from :meth:`Emails.get`.

    ``body`` and ``plain_text`` are returned by the API. When no plain text was sent, the API
    generates it from the HTML. ``send_at`` is the raw API value, such as
    ``"2026-11-16 2:36:59 PM"``; use :meth:`send_at_datetime` for a ``datetime``.
    """

    email_uid: str
    to_email: str
    to_name: str
    from_email: str
    from_name: str
    subject: str
    status: str
    body: str | None = field(default=None, repr=False)
    plain_text: str | None = field(default=None, repr=False)
    category: str | None = None
    send_at: str | int | None = None

    def send_at_datetime(self, tz: tzinfo = UTC) -> datetime | None:
        """Parse ``send_at`` into an aware ``datetime``, or return ``None`` if unrecognised.

        The API returns ``send_at`` without a UTC offset. Such a value is read in ``tz``
        (UTC by default). A value with an offset, or a Unix timestamp, keeps its own instant.
        """
        return _parse_send_at(self.send_at, tz)


@dataclass(frozen=True, slots=True)
class StoredAttachment:
    """A file stored with a sent email, from :meth:`Emails.attachments`.

    ``data`` is the base64 text returned by the API. An empty string is a zero-byte file.
    """

    name: str
    data: str = field(repr=False)

    def content(self) -> bytes:
        """Decode ``data`` to the file bytes."""
        try:
            return base64.b64decode("".join(self.data.split()), validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(
                "The Mail Blaze API returned attachment data that is not base64"
            ) from None


def _parse_send_at(value: str | int | None, tz: tzinfo) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return _from_timestamp(value)
    text = value.strip()
    if _UNIX.match(text):
        return _from_timestamp(int(text))
    try:
        for pattern in _OFFSET_FORMATS:
            match = pattern.match(text)
            if match:
                year, month, day, hour, minute, second, fraction, offset = match.groups()
                micro = int((fraction or "0").ljust(6, "0"))
                return datetime(
                    int(year),
                    int(month),
                    int(day),
                    int(hour),
                    int(minute),
                    int(second),
                    micro,
                    tzinfo=_offset(offset),
                )
        match = _NAIVE_12H.match(text)
        if match:
            year, month, day, hour, minute, second, meridiem = match.groups()
            hour12 = int(hour)
            if not 1 <= hour12 <= 12:
                return None
            hour24 = hour12 % 12 + (12 if meridiem.upper() == "PM" else 0)
            return datetime(
                int(year), int(month), int(day), hour24, int(minute), int(second), tzinfo=tz
            )
        match = _NAIVE_24H.match(text)
        if match:
            year, month, day, hour, minute, second = match.groups()
            return datetime(
                int(year), int(month), int(day), int(hour), int(minute), int(second), tzinfo=tz
            )
    except ValueError:
        return None
    return None


def _from_timestamp(value: int) -> datetime | None:
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _offset(text: str) -> timezone:
    if text == "Z":
        return UTC
    sign = -1 if text[0] == "-" else 1
    hours, minutes = int(text[1:3]), int(text[4:6])
    if hours > 23 or minutes > 59:
        raise ValueError("offset out of range")
    return timezone(sign * timedelta(hours=hours, minutes=minutes))
