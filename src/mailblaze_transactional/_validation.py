"""Input checks shared by the email builder and attachments.

Everything here is pure and has no I/O, so any client can reuse it.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping
from typing import TypeGuard, TypeVar

from .errors import ValidationError

__all__ = [
    "MergeTagValue",
    "assert_no_control_characters",
    "assert_utf8",
    "email_address",
    "filename",
    "header_value",
    "merge_tag_name",
    "merge_tag_value",
    "merge_tags",
]

MergeTagValue = str | int | float | bool | None

_LINE_BREAKS = frozenset("\r\n\u0085\u2028\u2029")

# Bidirectional embeddings, overrides and isolates (U+202A-U+202E, U+2066-U+2069) and invisible
# characters (U+200B, U+2060-U+2064, U+FEFF) can disguise a subject or name, for example
# "invoice\u202efdp.exe". The direction marks LRM (U+200E), RLM (U+200F) and ALM (U+061C) are
# allowed because Hebrew and Arabic text uses them, and the zero-width joiners (U+200C, U+200D)
# are allowed because emoji and several scripts need them.
_SPOOFING = frozenset(
    "\u200b"
    "\u202a\u202b\u202c\u202d\u202e"
    "\u2060\u2061\u2062\u2063\u2064"
    "\u2066\u2067\u2068\u2069"
    "\ufeff"
)

_MERGE_TAG_NAME = re.compile(r"[A-Z0-9_]+\Z", re.ASCII)

# Email address grammar: an ASCII local part (dot-atom or quoted string) and a fully qualified
# ASCII domain, or an address literal. Non-ASCII domains must be written in punycode.
_EMAIL = re.compile(
    r"^(?!(?:(?:\x22?\x5C[\x00-\x7E]\x22?)|(?:\x22?[^\x5C\x22]\x22?)){255,})"
    r"(?!(?:(?:\x22?\x5C[\x00-\x7E]\x22?)|(?:\x22?[^\x5C\x22]\x22?)){65,}@)"
    r"(?:(?:[\x21\x23-\x27\x2A\x2B\x2D\x2F-\x39\x3D\x3F\x5E-\x7E]+)"
    r"|(?:\x22(?:[\x01-\x08\x0B\x0C\x0E-\x1F\x21\x23-\x5B\x5D-\x7F]|(?:\x5C[\x00-\x7F]))*\x22))"
    r"(?:\.(?:(?:[\x21\x23-\x27\x2A\x2B\x2D\x2F-\x39\x3D\x3F\x5E-\x7E]+)"
    r"|(?:\x22(?:[\x01-\x08\x0B\x0C\x0E-\x1F\x21\x23-\x5B\x5D-\x7F]|(?:\x5C[\x00-\x7F]))*\x22)))*"
    r"@(?:(?:(?!.*[^.]{64,})(?:(?:(?:xn--)?[a-z0-9]+(?:-+[a-z0-9]+)*\.){1,126}){1,}"
    r"(?:(?:[a-z][a-z0-9]*)|(?:(?:xn--)[a-z0-9]+))(?:-+[a-z0-9]+)*)"
    r"|(?:\[(?:(?:IPv6:(?:(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){7})"
    r"|(?:(?!(?:.*[a-f0-9][:\]]){7,})(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){0,5})?::"
    r"(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){0,5})?)))"
    r"|(?:(?:IPv6:(?:(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){5}:)"
    r"|(?:(?!(?:.*[a-f0-9]:){5,})(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){0,3})?::"
    r"(?:[a-f0-9]{1,4}(?::[a-f0-9]{1,4}){0,3}:)?)))?"
    r"(?:(?:25[0-5])|(?:2[0-4][0-9])|(?:1[0-9]{2})|(?:[1-9]?[0-9]))"
    r"(?:\.(?:(?:25[0-5])|(?:2[0-4][0-9])|(?:1[0-9]{2})|(?:[1-9]?[0-9]))){3}))\]))\Z",
    re.ASCII | re.IGNORECASE,
)

_MAX_ADDRESS_LENGTH = 320
_MAX_FILENAME_BYTES = 255

# Only the ASCII space can survive the control-character checks, so it is the only character
# trimmed. Other Unicode spaces such as U+00A0 are kept.
_TRIM = " "


def assert_utf8(value: str, label: str) -> None:
    """Reject strings that cannot be encoded as UTF-8, such as lone surrogates."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValidationError(f"{label} must be valid UTF-8") from None


def assert_no_control_characters(value: str, label: str) -> None:
    """Reject line breaks (CR, LF, U+0085, U+2028, U+2029) and other C0 and C1 controls."""
    assert_utf8(value, label)
    if any(char in _LINE_BREAKS for char in value):
        raise ValidationError(f"{label} must not contain line breaks")
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValidationError(f"{label} must not contain control characters")


def header_value(value: str, label: str) -> str:
    """Validate a single-line value such as a subject or a display name and trim spaces."""
    _require_str(value, label)
    # Work on the plain contents, so a str subclass cannot change what is checked or sent.
    value = str.__str__(value)
    assert_no_control_characters(value, label)
    if any(char in _SPOOFING for char in value):
        raise ValidationError(
            f"{label} must not contain bidirectional override or invisible characters"
        )
    trimmed = value.strip(_TRIM)
    if trimmed == "":
        raise ValidationError(f"{label} must not be empty")
    return trimmed


def email_address(value: str, label: str) -> str:
    """Validate one email address."""
    value = header_value(value, label)
    if not value.isascii() or len(value) > _MAX_ADDRESS_LENGTH or _EMAIL.match(value) is None:
        raise ValidationError(f"{label} must be a valid email address")
    # A quoted local part may contain a comma, semicolon or angle bracket. Cc and Bcc are sent as
    # one comma-separated string and the display name is a separate field, so those characters
    # would split or disguise an address.
    if any(char in ",;<>" for char in value):
        raise ValidationError(f"{label} must not contain commas, semicolons, or angle brackets")
    return value


def filename(value: str) -> str:
    """Validate an attachment filename and trim spaces."""
    _require_str(value, "Attachment filename")
    value = str.__str__(value)
    assert_utf8(value, "Attachment filename")
    if "/" in value or "\\" in value:
        raise ValidationError("Attachment filename must not include a path")
    if any(char in _LINE_BREAKS or unicodedata.category(char) == "Cc" for char in value):
        raise ValidationError(
            "Attachment filename must not contain line breaks or control characters"
        )
    # Format characters include bidirectional overrides such as U+202E, which can disguise an
    # extension, and the direction marks, which have no use in a filename.
    if any(unicodedata.category(char) == "Cf" for char in value):
        raise ValidationError(
            "Attachment filename must not contain hidden or formatting characters"
        )
    value = value.strip(_TRIM)
    if len(value.encode("utf-8")) > _MAX_FILENAME_BYTES:
        raise ValidationError("Attachment filename is too long")
    if value in ("", ".", ".."):
        raise ValidationError("Attachment filename is invalid")
    return value


def plain_bytes(value: bytes | bytearray | memoryview) -> bytes:
    """Copy the stored bytes, bypassing a subclass's ``__bytes__``, ``__buffer__`` or slicing.

    ``bytes(value)`` uses ``__bytes__`` and, from Python 3.12, ``memoryview(value)`` uses
    ``__buffer__``, so both can be overridden. The base types' own ``__getitem__`` reads the
    stored contents. ``memoryview`` cannot be subclassed.
    """
    if has_type(value, bytes):
        return bytes.__getitem__(value, slice(None))
    if has_type(value, bytearray):
        return bytes(bytearray.__getitem__(value, slice(None)))
    if has_type(value, memoryview):
        return memoryview.tobytes(value)
    raise ValidationError("Expected bytes, bytearray or memoryview")


def merge_tag_name(name: object) -> str:
    if not has_type(name, str) or _MERGE_TAG_NAME.match(name) is None:
        raise ValidationError("Merge tag names must match [A-Z0-9_]")
    # str.__str__ gives the actual contents, even for a subclass that overrides __str__.
    return str.__str__(name)


def merge_tag_value(value: object) -> str:
    """Convert a merge tag value to the string that is sent.

    A template can place a merge tag in a single-line field such as the subject, so string values
    follow the same line break and control character rules as other header fields. Values are not
    trimmed. Subclasses are converted with the base type's method, so an overridden ``__str__``
    or ``__repr__`` cannot change the text after it was checked.
    """
    if has_type(value, bool):
        return "1" if value else "0"
    if value is None:
        return ""
    if has_type(value, int):
        try:
            return int.__repr__(value)
        except ValueError:
            # Python limits int-to-str conversion to a few thousand digits.
            raise ValidationError("Merge tag value is too large") from None
    if has_type(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            raise ValidationError("Merge tag values must be finite numbers")
        if number.is_integer() and abs(number) < 1e15:
            return int.__repr__(int(number))
        return float.__repr__(number)
    if has_type(value, str):
        text = str.__str__(value)
        assert_no_control_characters(text, "Merge tag value")
        return text
    raise ValidationError("Merge tag values must be str, int, float, bool, or None")


def merge_tags(tags: Mapping[str, MergeTagValue]) -> dict[str, str]:
    if not is_instance(tags, Mapping):
        raise ValidationError("merge_tags() takes a mapping of tag names to values")
    return {merge_tag_name(name): merge_tag_value(value) for name, value in tags.items()}


_T = TypeVar("_T")


def has_type(value: object, kind: type[_T]) -> TypeGuard[_T]:
    """:func:`is_a` for one concrete type, narrowing the value's static type."""
    return issubclass(type(value), kind)


def is_a(value: object, kind: type | tuple[type, ...]) -> bool:
    """Check a plain value's type (str, bytes, int, datetime, ...) at run time.

    This uses the real type rather than ``isinstance()``, which an object can satisfy by faking
    ``__class__``. For objects the caller supplies, such as a transport, an SSL context or a
    mapping, use :func:`is_instance`, so duck types and mocks keep working.
    """
    return issubclass(type(value), kind)


def is_instance(value: object, kind: type | tuple[type, ...]) -> bool:
    """``isinstance()`` for objects the caller supplies, whatever their static type says."""
    return isinstance(value, kind)


def _require_str(value: object, label: str) -> None:
    if not is_a(value, str):
        raise ValidationError(f"{label} must be a string")
