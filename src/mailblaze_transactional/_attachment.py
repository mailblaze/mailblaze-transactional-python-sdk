"""File attachments."""

from __future__ import annotations

import base64
import os
import stat
from dataclasses import dataclass, field
from typing import Final, NoReturn

from . import _validation
from .errors import ValidationError

__all__ = ["MAX_ATTACHMENT_ENCODED_BYTES", "Attachment"]

MAX_ATTACHMENT_ENCODED_BYTES: Final = 10 * 1024 * 1024
"""The largest attachment the API accepts, measured on the base64 text (10 MiB)."""

_MAX_RAW_BYTES: Final = MAX_ATTACHMENT_ENCODED_BYTES // 4 * 3


@dataclass(frozen=True, slots=True, init=False)
class Attachment:
    """A file to attach to an email.

    Create one with :meth:`from_bytes` or :meth:`from_path`. The content is base64-encoded once,
    when the attachment is created. Up to 10 MiB of base64 is accepted, which is 7.5 MiB of file
    bytes. A larger file raises :class:`~mailblaze_transactional.ValidationError` with
    ``error_code`` ``"150.005"`` before any request.
    """

    name: str
    data: str = field(repr=False)
    """The base64 text sent to the API."""

    def __init__(self) -> None:
        raise TypeError(
            "Create an Attachment with Attachment.from_bytes() or Attachment.from_path()"
        )

    @classmethod
    def _create(cls, name: str, encoded: str) -> Attachment:
        attachment = cls.__new__(cls)
        object.__setattr__(attachment, "name", name)
        object.__setattr__(attachment, "data", encoded)
        return attachment

    @classmethod
    def from_bytes(cls, name: str, data: bytes | bytearray | memoryview) -> Attachment:
        """Attach ``data`` under the filename ``name``.

        The filename must not include a path, a line break, a control character or a hidden or
        formatting character, and must be at most 255 UTF-8 bytes.
        """
        clean_name = _validation.filename(name)
        if not _validation.is_a(data, (bytes, bytearray, memoryview)):
            raise ValidationError("Attachment data must be bytes")
        # memoryview reads the buffer, so a subclass's __bytes__ cannot change the content.
        raw = memoryview(data).tobytes()
        _assert_raw_size(len(raw))
        encoded = base64.b64encode(raw).decode("ascii")
        if len(encoded) > MAX_ATTACHMENT_ENCODED_BYTES:
            _too_large()
        return cls._create(clean_name, encoded)

    @classmethod
    def from_path(cls, path: str | os.PathLike[str]) -> Attachment:
        """Attach a local file. Its base name is used as the filename.

        The size is checked before the file is read, and no more than the limit is read.
        """
        raw_path = os.fspath(path)
        if not _validation.is_a(raw_path, str):
            raise ValidationError("Attachment path must be a string")
        raw_path = str.__str__(raw_path)
        if any(char in raw_path for char in "\r\n\0"):
            raise ValidationError("Attachment path must not contain line breaks")
        try:
            info = os.stat(raw_path)
        except OSError:
            raise ValidationError("Attachment path is not a readable file") from None
        if not stat.S_ISREG(info.st_mode):
            raise ValidationError("Attachment path is not a readable file")
        _assert_raw_size(info.st_size)
        name = os.path.basename(raw_path.replace("\\", "/"))
        try:
            with open(raw_path, "rb") as handle:
                # Read one byte more than the limit, in case the file grew after the size check.
                raw = handle.read(_MAX_RAW_BYTES + 1)
        except OSError:
            raise ValidationError("Attachment path is not a readable file") from None
        return cls.from_bytes(name, raw)

    @property
    def encoded_size(self) -> int:
        """The length of the base64 text sent to the API."""
        return len(self.data)


def payload(attachment: Attachment) -> dict[str, str]:
    """The ``attachments`` entry sent to the API."""
    return {"name": attachment.name, "data": attachment.data}


def _assert_raw_size(size: int) -> None:
    if size < 0:
        raise ValidationError("Attachment size could not be read")
    if 4 * -(-size // 3) > MAX_ATTACHMENT_ENCODED_BYTES:
        _too_large()


def _too_large() -> NoReturn:
    raise ValidationError(
        "Attachment exceeds the 10MB size limit",
        error_code="150.005",
        error_message="Attachment exceeds the 10MB size limit",
    )
