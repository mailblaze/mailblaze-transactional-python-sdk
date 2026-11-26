"""Turn decoded API payloads into response models. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from .errors import ApiError
from .models import EmailPage, EmailRecord, EmailSummary, SendResult, StoredAttachment

JsonObject = Mapping[str, object]


def unexpected(field: str) -> ApiError:
    return ApiError(f"The Mail Blaze API returned an unexpected {field}")


def obj(value: object, field: str) -> JsonObject:
    if not isinstance(value, dict):
        raise unexpected(field)
    items = cast("dict[object, object]", value)
    for key in items:
        if not isinstance(key, str):
            raise unexpected(field)
    return cast("dict[str, object]", items)


def string(value: object, field: str) -> str:
    """A non-empty string."""
    if not isinstance(value, str) or value == "":
        raise unexpected(field)
    return value


def text(value: object, field: str) -> str:
    """Any string, including empty."""
    if not isinstance(value, str):
        raise unexpected(field)
    return value


def nullable_text(value: object, field: str) -> str | None:
    return None if value is None else text(value, field)


def nullable_int(value: object, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    raise unexpected(field)


def scalar_time(value: object) -> str | int | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise unexpected("send_at")


def send_result(payload: JsonObject) -> SendResult:
    warning = payload.get("warning")
    if warning is not None and not isinstance(warning, str):
        raise unexpected("warning")
    return SendResult(
        email_uid=string(payload.get("email_uid"), "email_uid"),
        code=string(payload.get("code"), "code"),
        warning=warning,
    )


def email_page(payload: JsonObject) -> EmailPage:
    data = obj(payload.get("data"), "data")
    records = data.get("records")
    if not isinstance(records, list):
        raise unexpected("records payload")
    summaries: list[EmailSummary] = []
    for item in cast("list[object]", records):
        record = obj(item, "record")
        summaries.append(
            EmailSummary(
                email_uid=string(record.get("email_uid"), "email_uid"),
                to_email=text(record.get("to_email"), "to_email"),
                subject=text(record.get("subject"), "subject"),
                status=text(record.get("status"), "status"),
            )
        )
    return EmailPage(
        records=tuple(summaries),
        code=string(payload.get("code"), "code"),
        count=nullable_int(data.get("count"), "count"),
        total_pages=nullable_int(data.get("total_pages"), "total_pages"),
        current_page=nullable_int(data.get("current_page"), "current_page"),
        next_page=nullable_int(data.get("next_page"), "next_page"),
        prev_page=nullable_int(data.get("prev_page"), "prev_page"),
    )


def email_record(payload: JsonObject) -> EmailRecord:
    data = obj(payload.get("data"), "data")
    record = obj(data.get("record"), "record")
    return EmailRecord(
        email_uid=string(record.get("email_uid"), "email_uid"),
        to_email=text(record.get("to_email"), "to_email"),
        to_name=text(record.get("to_name"), "to_name"),
        from_email=text(record.get("from_email"), "from_email"),
        from_name=text(record.get("from_name"), "from_name"),
        subject=text(record.get("subject"), "subject"),
        status=text(record.get("status"), "status"),
        body=nullable_text(record.get("body"), "body"),
        plain_text=nullable_text(record.get("plain_text"), "plain_text"),
        category=nullable_text(record.get("category"), "category"),
        send_at=scalar_time(record.get("send_at")),
    )


def stored_attachments(payload: JsonObject) -> list[StoredAttachment]:
    data = payload.get("data")
    if not isinstance(data, list):
        raise unexpected("attachment payload")
    files: list[StoredAttachment] = []
    for item in cast("list[object]", data):
        file = obj(item, "attachment")
        # An empty data string is a zero-byte file, not an error.
        files.append(
            StoredAttachment(
                name=text(file.get("name"), "attachment name"),
                data=text(file.get("data"), "attachment data"),
            )
        )
    return files
