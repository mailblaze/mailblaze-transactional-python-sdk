"""The immutable email builder."""

from __future__ import annotations

import base64
import dataclasses
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone

from . import _validation
from ._attachment import Attachment, payload
from ._validation import MergeTagValue, has_type, is_a, is_instance
from .errors import ValidationError

__all__ = ["Email", "MergeTagValue"]

_HTML_BLANK = " \t\n\r\0\x0b"
_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}\Z"
)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Email:
    """An email to send.

    ``Email`` is immutable. Every method returns a new ``Email`` and leaves the original unchanged,
    so a base email can be shared::

        base = Email().from_("billing@example.com", "Acme").subject("Your receipt")
        a = base.to("a@example.com", "A").html("<p>Hi A</p>")
        b = base.to("b@example.com", "B").html("<p>Hi B</p>")  # a still goes to A

    Always use the returned value. A call whose result is discarded has no effect.

    ``to()``, ``from_()`` and ``subject()`` are required, and exactly one of ``html()`` and
    ``template_id()``. Invalid input raises :class:`~mailblaze_transactional.ValidationError`
    when the method is called, before any request.
    """

    _to_email: str | None = None
    _to_name: str | None = None
    _from_email: str | None = None
    _from_name: str | None = None
    _subject: str | None = None
    _html: str | None = None
    _text: str | None = None
    _template_id: str | None = None
    _merge_tags: tuple[tuple[str, str], ...] = ()
    _reply_to_email: str | None = None
    _reply_to_name: str | None = None
    _cc: tuple[str, ...] = ()
    _bcc: tuple[str, ...] = ()
    _category: str | None = None
    _send_at: str | None = None
    _attachments: tuple[Attachment, ...] = field(default=())

    def to(self, email: str, name: str) -> Email:
        """Set the recipient."""
        return dataclasses.replace(
            self,
            _to_email=_validation.email_address(email, "Recipient email"),
            _to_name=_validation.header_value(name, "Recipient name"),
        )

    def from_(self, email: str, name: str) -> Email:
        """Set the sender. The address must be on a domain verified in Mail Blaze."""
        return dataclasses.replace(
            self,
            _from_email=_validation.email_address(email, "From email"),
            _from_name=_validation.header_value(name, "From name"),
        )

    def subject(self, subject: str) -> Email:
        """Set the subject. Line breaks, control characters and bidi overrides are rejected."""
        return dataclasses.replace(self, _subject=_validation.header_value(subject, "Subject"))

    def html(self, html: str | bytes) -> Email:
        """Set the HTML body. ``bytes`` must be UTF-8. The client base64-encodes it."""
        value = _body_text(html, "html()")
        if value.strip(_HTML_BLANK) == "":
            raise ValidationError("html() must not be empty")
        if self._template_id is not None or self._merge_tags:
            raise ValidationError("html() cannot be combined with template_id()")
        return dataclasses.replace(self, _html=value)

    def text(self, text: str | bytes) -> Email:
        """Set the plain-text part. Only valid with :meth:`html`."""
        value = _body_text(text, "text()")
        if self._template_id is not None:
            raise ValidationError("text() cannot be combined with template_id()")
        return dataclasses.replace(self, _text=value)

    def template_id(self, template_id: str) -> Email:
        """Send a saved template instead of HTML."""
        if self._html is not None or self._text is not None:
            raise ValidationError("template_id() cannot be combined with html() or text()")
        return dataclasses.replace(
            self, _template_id=_validation.header_value(template_id, "Template id")
        )

    def merge_tags(self, tags: Mapping[str, MergeTagValue]) -> Email:
        """Add merge tag values for the template. Each call adds to the tags already set.

        Names must match ``[A-Z0-9_]``. ``MAILBLAZE_PREHEADER`` sets the preheader. Values may be
        ``str``, ``int``, ``float``, ``bool`` (sent as ``"1"`` or ``"0"``) or ``None`` (sent as
        ``""``). String values must not contain line breaks or control characters, including
        tab, and are sent without trimming.
        """
        if self._html is not None or self._text is not None:
            raise ValidationError("merge_tags() cannot be combined with html() or text()")
        merged = dict(self._merge_tags)
        merged.update(_validation.merge_tags(tags))
        return dataclasses.replace(self, _merge_tags=tuple(merged.items()))

    def reply_to(self, email: str, name: str | None = None) -> Email:
        """Set the Reply-To address and an optional display name."""
        return dataclasses.replace(
            self,
            _reply_to_email=_validation.email_address(email, "Reply-to email"),
            _reply_to_name=None
            if name is None
            else _validation.header_value(name, "Reply-to name"),
        )

    def cc(self, *addresses: str) -> Email:
        """Add Cc addresses. Each call adds to the addresses already set."""
        added = tuple(_validation.email_address(a, "Cc email") for a in addresses)
        return dataclasses.replace(self, _cc=self._cc + added)

    def bcc(self, *addresses: str) -> Email:
        """Add Bcc addresses. Each call adds to the addresses already set."""
        added = tuple(_validation.email_address(a, "Bcc email") for a in addresses)
        return dataclasses.replace(self, _bcc=self._bcc + added)

    def category(self, category: str) -> Email:
        """Set a category for reporting."""
        return dataclasses.replace(self, _category=_validation.header_value(category, "Category"))

    def send_at(self, when: datetime) -> Email:
        """Schedule the email. ``when`` must be timezone-aware.

        It is sent with its UTC offset and whole seconds, for example
        ``2026-11-17T14:57:09+08:00``. A time in the past sends immediately.
        """
        return dataclasses.replace(self, _send_at=_format_send_at(when))

    def attach(self, *attachments: Attachment) -> Email:
        """Add attachments. Each call adds to the attachments already set."""
        for attachment in attachments:
            if not is_instance(attachment, Attachment):
                raise ValidationError("attach() takes Attachment objects")
        return dataclasses.replace(self, _attachments=self._attachments + attachments)

    def to_request_body(self) -> dict[str, object]:
        """Return the JSON body for ``POST /transactional``.

        Raises :class:`~mailblaze_transactional.ValidationError` when a required part is missing.
        """
        if (
            self._to_email is None
            or self._to_name is None
            or self._from_email is None
            or self._from_name is None
            or self._subject is None
        ):
            raise ValidationError("to(), from_(), and subject() are required")
        if (self._html is None) == (self._template_id is None):
            raise ValidationError(
                "Either html() or template_id() is required",
                error_code="150.012",
                error_message="Either body or template_id must be provided",
            )

        body: dict[str, object] = {
            "to_email": self._to_email,
            "to_name": self._to_name,
            "from_email": self._from_email,
            "from_name": self._from_name,
            "subject": self._subject,
        }
        if self._reply_to_email is not None:
            body["reply_to_email"] = self._reply_to_email
        if self._reply_to_name is not None:
            body["reply_to_name"] = self._reply_to_name
        if self._cc:
            body["cc"] = ",".join(self._cc)
        if self._bcc:
            body["bcc"] = ",".join(self._bcc)
        if self._category is not None:
            body["category"] = self._category
        if self._send_at is not None:
            body["send_at"] = self._send_at
        if self._template_id is not None:
            body["template_id"] = self._template_id
            body["merge_tags"] = dict(self._merge_tags)
        else:
            body["body"] = _base64(self._html or "")
            if self._text is not None:
                body["plain_text"] = _base64(self._text)
        if self._attachments:
            body["attachments"] = [payload(a) for a in self._attachments]
        return body

    def __repr__(self) -> str:
        parts = [f"to={self._to_email!r}", f"subject={self._subject!r}"]
        if self._template_id is not None:
            parts.append(f"template_id={self._template_id!r}")
        if self._attachments:
            parts.append(f"attachments={len(self._attachments)}")
        return f"Email({', '.join(parts)})"


def _body_text(value: str | bytes, label: str) -> str:
    if has_type(value, bytes) or has_type(value, bytearray):
        try:
            return _validation.plain_bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            raise ValidationError(f"{label} must be valid UTF-8") from None
    if not has_type(value, str):
        raise ValidationError(f"{label} takes str or bytes")
    text = str.__str__(value)
    _validation.assert_utf8(text, label)
    return text


def _base64(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _format_send_at(when: datetime) -> str:
    if not is_a(when, datetime):
        raise ValidationError("send_at() takes a datetime")
    # Unbound datetime methods and the field descriptors read the real value, so a subclass
    # that overrides utcoffset(), isoformat(), __str__ or the fields cannot change what is sent.
    try:
        offset = datetime.utcoffset(when)
    except (ValueError, TypeError, OverflowError):
        # A custom tzinfo returned an offset of a day or more, or something not a timedelta.
        raise ValidationError(
            "send_at() needs a time zone whose offset is a timedelta of less than 24 hours"
        ) from None
    if offset is not None:
        offset = _plain_timedelta(offset)
    if offset is None:
        raise ValidationError(
            "send_at() needs a timezone-aware datetime, for example "
            "datetime(..., tzinfo=timezone.utc)"
        )
    plain = datetime(
        _field(when, "year"),
        _field(when, "month"),
        _field(when, "day"),
        _field(when, "hour"),
        _field(when, "minute"),
        _field(when, "second"),
        tzinfo=timezone(offset),
    )
    # RFC 3339 offsets have whole minutes. Historic zones with second offsets are sent in UTC.
    if offset % timedelta(minutes=1):
        try:
            plain = plain.astimezone(UTC)
        except (ValueError, OverflowError):
            raise ValidationError("send_at() is out of range when converted to UTC") from None
    text = datetime.isoformat(plain, timespec="seconds")
    if _RFC3339.match(text) is None:  # pragma: no cover - defensive
        raise ValidationError("send_at() could not be formatted as an RFC 3339 time")
    return text


def _plain_timedelta(value: timedelta) -> timedelta:
    return timedelta(
        days=_field(value, "days"),
        seconds=_field(value, "seconds"),
        microseconds=_field(value, "microseconds"),
    )


def _field(when: datetime | timedelta, name: str) -> int:
    owner: type = (
        timedelta
        if isinstance(when, timedelta)
        else date
        if name in ("year", "month", "day")
        else datetime
    )
    value: object = vars(owner)[name].__get__(when, owner)
    if not isinstance(value, int):  # pragma: no cover - the C descriptors always return int
        raise ValidationError("send_at() takes a datetime")
    return int.__index__(value)
