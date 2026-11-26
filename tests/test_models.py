from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from mailblaze_transactional import ApiError, EmailRecord, StoredAttachment


def _record(send_at: str | int | None) -> EmailRecord:
    return EmailRecord(
        email_uid="u",
        to_email="a@example.com",
        to_name="A",
        from_email="b@example.com",
        from_name="B",
        subject="S",
        status="sent",
        send_at=send_at,
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-16 2:36:59 PM", datetime(2026, 11, 16, 14, 36, 59, tzinfo=UTC)),
        ("2026-11-16 12:05:00 AM", datetime(2026, 11, 16, 0, 5, 0, tzinfo=UTC)),
        ("2026-11-16 12:05:00 pm", datetime(2026, 11, 16, 12, 5, 0, tzinfo=UTC)),
        ("2026-11-16 14:36:59", datetime(2026, 11, 16, 14, 36, 59, tzinfo=UTC)),
        ("2026-11-16T14:36:59", datetime(2026, 11, 16, 14, 36, 59, tzinfo=UTC)),
        (" 2026-11-16 14:36:59 ", datetime(2026, 11, 16, 14, 36, 59, tzinfo=UTC)),
        (
            "2026-11-17T14:57:09+08:00",
            datetime(2026, 11, 17, 14, 57, 9, tzinfo=timezone(timedelta(hours=8))),
        ),
        (
            "2026-11-17 09:00:00-05:00",
            datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone(timedelta(hours=-5))),
        ),
        ("2026-11-17T06:57:09.25Z", datetime(2026, 11, 17, 6, 57, 9, 250000, tzinfo=UTC)),
        (1763303819, datetime.fromtimestamp(1763303819, tz=UTC)),
        ("1763303819", datetime.fromtimestamp(1763303819, tz=UTC)),
    ],
)
def test_send_at_datetime(raw: str | int, expected: datetime) -> None:
    parsed = _record(raw).send_at_datetime()
    assert parsed == expected
    assert parsed is not None
    assert parsed.tzinfo is not None


def test_send_at_datetime_uses_the_given_zone_for_values_without_an_offset() -> None:
    manila = ZoneInfo("Asia/Manila")
    assert _record("2026-11-16 2:36:59 PM").send_at_datetime(manila) == datetime(
        2026, 11, 16, 14, 36, 59, tzinfo=manila
    )
    # A value with an offset keeps its own instant.
    parsed = _record("2026-11-17T14:57:09+08:00").send_at_datetime(manila)
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(hours=8)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "soon",
        "2026-13-01 10:00:00",
        "2026-11-16 13:00:00 PM",
        "2026-11-16 0:00:00 AM",
        "2026-02-30T10:00:00+00:00",
        "2026-11-16T10:00:00+24:00",
        "99999999999999",
        "2026/11/16",
    ],
)
def test_send_at_datetime_returns_none_when_unrecognised(raw: str | None) -> None:
    assert _record(raw).send_at_datetime() is None


def test_send_at_datetime_handles_out_of_range_timestamps() -> None:
    assert _record(999_999_999_999).send_at_datetime() is None


def test_stored_attachment_content() -> None:
    assert StoredAttachment("a.txt", "aGVsbG8=").content() == b"hello"
    assert StoredAttachment("empty.txt", "").content() == b""
    assert StoredAttachment("wrapped.txt", "aGVs\nbG8=").content() == b"hello"
    with pytest.raises(ApiError, match="not base64"):
        StoredAttachment("bad.txt", "***").content()


def test_reprs_hide_bodies() -> None:
    record = EmailRecord(
        email_uid="u",
        to_email="a@example.com",
        to_name="A",
        from_email="b@example.com",
        from_name="B",
        subject="S",
        status="sent",
        body="<p>private</p>",
        plain_text="private",
    )
    assert "private" not in repr(record)
    assert "aGVsbG8=" not in repr(StoredAttachment("a.txt", "aGVsbG8="))
