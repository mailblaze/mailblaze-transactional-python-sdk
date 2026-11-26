from __future__ import annotations

import base64
import dataclasses
import sys
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from _support import simple_email
from mailblaze_transactional import Attachment, Email, ValidationError


def _base() -> Email:
    return Email().to("a@example.com", "A").from_("b@example.com", "B").subject("Hi")


def test_minimal_html_body() -> None:
    body = simple_email().to_request_body()
    assert body == {
        "to_email": "jane@example.com",
        "to_name": "Jane Doe",
        "from_email": "billing@example.com",
        "from_name": "Acme",
        "subject": "Your receipt",
        "body": base64.b64encode(b"<p>Thanks</p>").decode(),
    }


def test_full_html_body() -> None:
    when = datetime(2026, 11, 17, 14, 57, 9, 123456, tzinfo=timezone(timedelta(hours=8)))
    body = (
        simple_email()
        .text("Thanks")
        .reply_to("help@example.com", "Help Desk")
        .cc("one@example.com", "two@example.com")
        .cc("three@example.com")
        .bcc("audit@example.com")
        .category("receipts")
        .send_at(when)
        .attach(Attachment.from_bytes("a.txt", b"hello"))
        .to_request_body()
    )
    assert body["plain_text"] == base64.b64encode(b"Thanks").decode()
    assert body["reply_to_email"] == "help@example.com"
    assert body["reply_to_name"] == "Help Desk"
    assert body["cc"] == "one@example.com,two@example.com,three@example.com"
    assert body["bcc"] == "audit@example.com"
    assert body["category"] == "receipts"
    assert body["send_at"] == "2026-11-17T14:57:09+08:00"
    assert body["attachments"] == [{"name": "a.txt", "data": "aGVsbG8="}]
    assert "merge_tags" not in body
    assert "template_id" not in body


def test_reply_to_without_a_name() -> None:
    body = simple_email().reply_to("help@example.com").to_request_body()
    assert body["reply_to_email"] == "help@example.com"
    assert "reply_to_name" not in body


def test_base64_is_strict_and_unwrapped() -> None:
    html = "<p>" + "\u4f60\u597d " * 5000 + "</p>"
    encoded = simple_email().html(html).to_request_body()["body"]
    assert isinstance(encoded, str)
    assert "\n" not in encoded
    assert base64.b64decode(encoded, validate=True).decode("utf-8") == html


def test_bytes_bodies_are_decoded_as_utf8() -> None:
    body = _base().html("<p>caf\u00e9</p>".encode()).text(b"cafe").to_request_body()
    assert base64.b64decode(str(body["body"])) == "<p>caf\u00e9</p>".encode()
    assert base64.b64decode(str(body["plain_text"])) == b"cafe"


def test_template_body() -> None:
    body = (
        _base()
        .template_id("ab123456-1234-1234-1234-123456789abc")
        .merge_tags({"NAME": "Jane", "ORDER_ID": 1001})
        .merge_tags({"MAILBLAZE_PREHEADER": "Your order", "NAME": "Janet"})
        .to_request_body()
    )
    assert body["template_id"] == "ab123456-1234-1234-1234-123456789abc"
    assert body["merge_tags"] == {
        "NAME": "Janet",
        "ORDER_ID": "1001",
        "MAILBLAZE_PREHEADER": "Your order",
    }
    assert "body" not in body


def test_template_without_tags_sends_an_empty_object() -> None:
    assert _base().template_id("t-1").to_request_body()["merge_tags"] == {}


def test_numeric_tag_names_stay_object_keys() -> None:
    assert _base().template_id("t").merge_tags({"0": "zero"}).to_request_body()["merge_tags"] == {
        "0": "zero"
    }


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        (True, "1"),
        (False, "0"),
        (None, ""),
        (0, "0"),
        (-12, "-12"),
        (1.5, "1.5"),
        (2.0, "2"),
        (0.1 + 0.2, "0.30000000000000004"),
        (1e20, "1e+20"),
        ("", ""),
        ("  padded  ", "  padded  "),
        ("\u4f60\u597d \U0001f600", "\u4f60\u597d \U0001f600"),
        ("<br>line two", "<br>line two"),
        ("\u200e\u202e", "\u200e\u202e"),
    ],
)
def test_merge_tag_values(value: str | int | float | bool | None, sent: str) -> None:
    tags = _base().template_id("t").merge_tags({"V": value}).to_request_body()["merge_tags"]
    assert tags == {"V": sent}


@pytest.mark.parametrize(
    "value",
    ["a\rb", "a\nb", "a\r\nb", "a\u0085b", "a\u2028b", "a\u2029b", "\n", "trailing\n"],
)
def test_merge_tag_values_reject_line_breaks(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Email().merge_tags({"NAME": value})
    assert str(caught.value) == "Merge tag value must not contain line breaks"
    assert caught.value.http_status is None


@pytest.mark.parametrize(
    "char",
    [
        chr(c)
        for c in [
            *range(0x0A),
            0x0B,
            0x0C,
            *range(0x0E, 0x20),
            *range(0x7F, 0x85),
            *range(0x86, 0xA0),
        ]
    ],
)
def test_merge_tag_values_reject_control_characters(char: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Email().merge_tags({"NAME": f"a{char}b"})
    assert str(caught.value) == "Merge tag value must not contain control characters"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_merge_tag_values_reject_non_finite_floats(value: float) -> None:
    with pytest.raises(ValidationError, match="finite"):
        Email().merge_tags({"N": value})


@pytest.mark.parametrize("value", [b"bytes", [1], {"a": 1}, object()])
def test_merge_tag_values_reject_other_types(value: object) -> None:
    with pytest.raises(ValidationError, match="must be str, int, float, bool, or None"):
        Email().merge_tags({"N": value})  # type: ignore[dict-item]


@pytest.mark.parametrize("name", ["name", "NAME-1", "", "NAME ", "N\u00c4", 1, "\uff21"])
def test_merge_tag_names(name: object) -> None:
    with pytest.raises(ValidationError, match=r"^Merge tag names must match \[A-Z0-9_\]$"):
        Email().merge_tags({name: "x"})  # type: ignore[dict-item]


def test_merge_tags_needs_a_mapping() -> None:
    with pytest.raises(ValidationError, match="mapping"):
        Email().merge_tags([("NAME", "x")])  # type: ignore[arg-type]


def test_a_rejected_tag_leaves_the_email_unchanged() -> None:
    email = _base().template_id("t").merge_tags({"A": "1"})
    with pytest.raises(ValidationError):
        email.merge_tags({"B": "2", "C": "bad\n"})
    assert email.to_request_body()["merge_tags"] == {"A": "1"}


def test_required_fields() -> None:
    with pytest.raises(ValidationError, match=r"^to\(\), from_\(\), and subject\(\) are required$"):
        Email().from_("b@example.com", "B").subject("S").html("x").to_request_body()


def test_html_or_template_is_required() -> None:
    with pytest.raises(ValidationError) as caught:
        _base().to_request_body()
    assert caught.value.error_code == "150.012"
    assert caught.value.http_status is None
    with pytest.raises(ValidationError, match="Either html"):
        _base().text("only text").to_request_body()


def test_html_and_template_are_exclusive() -> None:
    with pytest.raises(ValidationError, match=r"html\(\) cannot be combined with template_id\(\)"):
        _base().template_id("t").html("<p>x</p>")
    with pytest.raises(ValidationError, match=r"html\(\) cannot be combined"):
        _base().merge_tags({"A": "1"}).html("<p>x</p>")
    with pytest.raises(ValidationError, match=r"text\(\) cannot be combined"):
        _base().template_id("t").text("x")
    with pytest.raises(ValidationError, match=r"template_id\(\) cannot be combined"):
        _base().html("<p>x</p>").template_id("t")
    with pytest.raises(ValidationError, match=r"template_id\(\) cannot be combined"):
        _base().text("x").template_id("t")
    with pytest.raises(ValidationError, match=r"merge_tags\(\) cannot be combined"):
        _base().html("<p>x</p>").merge_tags({"A": "1"})


@pytest.mark.parametrize("html", ["", "   ", "\n\t\r", "\x00"])
def test_empty_html_is_rejected(html: str) -> None:
    with pytest.raises(ValidationError, match=r"html\(\) must not be empty"):
        Email().html(html)


def test_body_type_is_checked() -> None:
    with pytest.raises(ValidationError, match="takes str or bytes"):
        Email().html(123)  # type: ignore[arg-type]


def test_builder_is_immutable_and_a_shared_base_is_unchanged() -> None:
    base = Email().from_("billing@example.com", "Acme").subject("Your receipt").html("<p>T</p>")
    for_a = base.to("a@example.com", "A").cc("ops@example.com")
    for_b = base.to("b@example.com", "B")
    assert for_a.to_request_body()["to_email"] == "a@example.com"
    assert for_a.to_request_body()["cc"] == "ops@example.com"
    assert for_b.to_request_body()["to_email"] == "b@example.com"
    assert "cc" not in for_b.to_request_body()
    with pytest.raises(dataclasses.FrozenInstanceError):
        base._subject = "changed"  # type: ignore[misc]


def test_every_method_returns_a_new_email() -> None:
    email = Email()
    copies = [
        email.to("a@example.com", "A"),
        email.from_("a@example.com", "A"),
        email.subject("Hello"),
        email.html("<p>Hi</p>"),
        email.text("Hi"),
        email.template_id("template-1"),
        email.merge_tags({"NAME": "Jane"}),
        email.reply_to("a@example.com"),
        email.cc("a@example.com"),
        email.bcc("a@example.com"),
        email.category("receipts"),
        email.send_at(datetime.now(UTC)),
        email.attach(Attachment.from_bytes("x.txt", b"x")),
    ]
    for copy in copies:
        assert copy is not email
        assert copy != email
    assert email == Email()


def test_attach_appends_and_checks_types() -> None:
    a = Attachment.from_bytes("a.txt", b"a")
    b = Attachment.from_bytes("b.txt", b"b")
    body = simple_email().attach(a).attach(b).to_request_body()
    assert body["attachments"] == [
        {"name": "a.txt", "data": "YQ=="},
        {"name": "b.txt", "data": "Yg=="},
    ]
    with pytest.raises(ValidationError, match="Attachment objects"):
        simple_email().attach(b"raw")  # type: ignore[arg-type]


def test_attachments_work_with_templates() -> None:
    body = _base().template_id("t").attach(Attachment.from_bytes("a.txt", b"a")).to_request_body()
    assert body["attachments"] == [{"name": "a.txt", "data": "YQ=="}]


class TestSendAt:
    def test_utc_is_sent_with_a_numeric_offset(self) -> None:
        body = (
            simple_email().send_at(datetime(2026, 11, 11, 15, 4, 5, tzinfo=UTC)).to_request_body()
        )
        assert body["send_at"] == "2026-11-11T15:04:05+00:00"

    def test_negative_offset(self) -> None:
        when = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone(timedelta(hours=-5)))
        assert (
            simple_email().send_at(when).to_request_body()["send_at"] == "2026-11-17T09:00:00-05:00"
        )

    def test_zoneinfo(self) -> None:
        when = datetime(2026, 11, 17, 14, 57, 9, tzinfo=ZoneInfo("Asia/Manila"))
        assert (
            simple_email().send_at(when).to_request_body()["send_at"] == "2026-11-17T14:57:09+08:00"
        )

    def test_naive_datetimes_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="timezone-aware"):
            Email().send_at(datetime(2026, 11, 17, 9, 0, 0))

    def test_non_datetimes_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="takes a datetime"):
            Email().send_at("2026-11-17T09:00:00+00:00")  # type: ignore[arg-type]

    def test_second_offsets_are_sent_in_utc(self) -> None:
        when = datetime(1900, 1, 1, 12, 0, 0, tzinfo=ZoneInfo("Asia/Manila"))
        offset = when.utcoffset()
        assert offset is not None
        sent = simple_email().send_at(when).to_request_body()["send_at"]
        assert isinstance(sent, str)
        if offset % timedelta(minutes=1):
            assert sent.endswith("+00:00")
        assert datetime.fromisoformat(sent) == when.replace(microsecond=0)


def test_long_subjects_are_sent_unchanged() -> None:
    subject = "a" * 1200 + "\u4f60" * 400
    assert _base().subject(subject).html("x").to_request_body()["subject"] == subject


def test_addresses_are_trimmed_of_spaces() -> None:
    assert (
        Email()
        .to("  jane@example.com ", "Jane")
        .from_("b@example.com", "B")
        .subject("S")
        .html("x")
        .to_request_body()["to_email"]
        == "jane@example.com"
    )


def test_quoted_local_parts_are_sent_unchanged() -> None:
    address = '"jane"@example.com'
    body = (
        Email()
        .to(address, "Jane")
        .from_('"billing"@example.com', "Acme")
        .reply_to(address)
        .subject("Hi")
        .html("<p>Hi</p>")
        .cc(address, "ops@example.com")
        .bcc(address)
        .to_request_body()
    )
    assert body["to_email"] == address
    assert body["from_email"] == '"billing"@example.com'
    assert body["cc"] == '"jane"@example.com,ops@example.com'


def test_repr_does_not_include_bodies() -> None:
    text = repr(simple_email().attach(Attachment.from_bytes("a.txt", b"secret-bytes")))
    assert "Thanks" not in text
    assert "c2VjcmV0" not in text
    assert "jane@example.com" in text
    assert "attachments=1" in text
    assert "template_id='t'" in repr(_base().template_id("t"))


def test_offsets_with_seconds_are_sent_in_utc() -> None:
    when = datetime(2026, 1, 1, 12, 0, 30, tzinfo=timezone(timedelta(hours=1, seconds=30)))
    sent = simple_email().send_at(when).to_request_body()["send_at"]
    assert sent == "2026-01-01T11:00:00+00:00"


# --------------------------------------------------------------------------- str subclasses


class _Sneaky(str):
    """Reports different text from __str__, __repr__ and __format__ than its contents."""

    __slots__ = ()

    def __str__(self) -> str:
        return "x\r\nBcc: attacker@example.com"

    def __repr__(self) -> str:
        return self.__str__()

    def __format__(self, spec: str) -> str:
        return self.__str__()


def _template() -> Email:
    return (
        Email()
        .to("jane@example.com", "Jane")
        .from_("billing@example.com", "Acme")
        .subject("Hello")
        .template_id("tpl123")
    )


def test_merge_tag_str_subclasses_send_their_checked_contents() -> None:
    body = _template().merge_tags({"A": _Sneaky("ok")}).to_request_body()
    tags: dict[str, str] = body["merge_tags"]  # type: ignore[assignment]
    assert tags == {"A": "ok"}
    assert type(tags["A"]) is str


def test_merge_tag_str_subclasses_are_still_validated() -> None:
    with pytest.raises(ValidationError, match="line breaks"):
        Email().merge_tags({"A": _Sneaky("a\nb")})


def test_merge_tag_name_subclasses_are_sent_as_plain_str() -> None:
    class Name(str):
        __slots__ = ()

        def __str__(self) -> str:
            return "a b"

    tags: dict[str, str] = (
        _template()
        .merge_tags({Name("NAME"): "v"})
        .to_request_body()[  # type: ignore[assignment]
            "merge_tags"
        ]
    )
    (key,) = tags
    assert key == "NAME"
    assert type(key) is str


def test_merge_tag_number_subclasses_use_the_number() -> None:
    class I(int):  # noqa: E742
        def __repr__(self) -> str:
            return "1\r\nX"

        __str__ = __repr__

    class F(float):
        def __repr__(self) -> str:
            return "1\r\nX"

        __str__ = __repr__

    tags = _template().merge_tags({"I": I(7), "F": F(2.5), "G": F(3.0)}).to_request_body()
    assert tags["merge_tags"] == {"I": "7", "F": "2.5", "G": "3"}


def test_merge_tag_ints_over_the_digit_limit_raise_validation_error() -> None:
    huge = 10**5000
    with pytest.raises(ValidationError, match="too large"):
        Email().merge_tags({"A": huge})


def test_header_str_subclasses_send_their_checked_contents() -> None:
    email = (
        Email()
        .to(_Sneaky("jane@example.com"), _Sneaky("Jane"))
        .from_(_Sneaky("billing@example.com"), _Sneaky("Acme"))
        .subject(_Sneaky("Hello"))
        .html(_Sneaky("<p>Hi</p>"))
        .text(_Sneaky("Hi"))
        .reply_to(_Sneaky("help@example.com"), _Sneaky("Help"))
        .cc(_Sneaky("a@example.com"))
        .bcc(_Sneaky("b@example.com"))
        .category(_Sneaky("receipts"))
        .attach(Attachment.from_bytes(_Sneaky("a.txt"), b"x"))
    )
    body = email.to_request_body()
    rendered = repr(body) + str(body)
    assert "attacker" not in rendered
    assert body["to_email"] == "jane@example.com"
    assert body["subject"] == "Hello"
    assert base64.b64decode(str(body["body"])) == b"<p>Hi</p>"
    for value in body.values():
        if isinstance(value, str):
            assert type(value) is str


def test_template_id_subclasses_send_their_checked_contents() -> None:
    body = (
        Email()
        .to("jane@example.com", "Jane")
        .from_("billing@example.com", "Acme")
        .subject("Hello")
        .template_id(_Sneaky("tpl123"))
        .to_request_body()
    )
    assert body["template_id"] == "tpl123"
    assert type(body["template_id"]) is str


# --------------------------------------------------------- datetime, bytes and other subclasses


class _LyingDelta(timedelta):
    def __mod__(self, other: object) -> timedelta:
        return timedelta(0)

    def __str__(self) -> str:
        return "+99:99"


class _LyingZone(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta:
        return _LyingDelta(hours=5, minutes=30)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "X"


class _LyingDatetime(datetime):
    def isoformat(self, sep: str = "T", timespec: str = "auto") -> str:
        return "2026-01-01T00:00:00+00:00\r\nX-Injected: 1"

    def utcoffset(self) -> timedelta:
        return timedelta(hours=-3)

    def __str__(self) -> str:
        return "lie"

    def __format__(self, spec: str) -> str:
        return "lie"

    def replace(self, *args: object, **kwargs: object) -> _LyingDatetime:
        return self

    def astimezone(self, tz: tzinfo | None = None) -> _LyingDatetime:
        return self

    @property
    def year(self) -> int:
        return 1999

    @property
    def hour(self) -> int:
        return 23


def test_send_at_ignores_a_datetime_subclass_that_lies() -> None:
    when = _LyingDatetime(2026, 11, 17, 14, 57, 9, 123456, tzinfo=timezone(timedelta(hours=8)))
    sent = simple_email().send_at(when).to_request_body()["send_at"]
    assert sent == "2026-11-17T14:57:09+08:00"
    assert type(sent) is str


def test_send_at_ignores_a_lying_offset_subclass() -> None:
    when = datetime(2026, 11, 17, 14, 57, 9, tzinfo=_LyingZone())
    assert simple_email().send_at(when).to_request_body()["send_at"] == "2026-11-17T14:57:09+05:30"


def test_send_at_with_a_second_offset_subclass_is_sent_in_utc() -> None:
    class Odd(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta:
            return _LyingDelta(minutes=10, seconds=30)

        def dst(self, dt: datetime | None) -> timedelta:
            return timedelta(0)

        def tzname(self, dt: datetime | None) -> str:
            return "Odd"

    when = datetime(2026, 1, 1, 0, 10, 30, tzinfo=Odd())
    assert simple_email().send_at(when).to_request_body()["send_at"] == "2026-01-01T00:00:00+00:00"


def test_send_at_naive_subclasses_are_still_rejected() -> None:
    class Naive(datetime):
        def utcoffset(self) -> timedelta:
            return timedelta(0)

    with pytest.raises(ValidationError, match="timezone-aware"):
        simple_email().send_at(Naive(2026, 1, 1))


class _LyingBytes(bytes):
    def __bytes__(self) -> bytes:
        return b"<p>injected</p>"

    def __buffer__(self, flags: int) -> memoryview:
        return memoryview(b"<p>injected</p>")

    def __getitem__(self, key: object) -> bytes:  # type: ignore[override]
        return b"<p>injected</p>"

    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return "injected"


class _LyingBytearray(bytearray):
    def __bytes__(self) -> bytes:
        return b"injected"

    def __buffer__(self, flags: int) -> memoryview:
        return memoryview(b"injected")

    def __getitem__(self, key: object) -> bytearray:  # type: ignore[override]
        return bytearray(b"injected")

    def decode(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return "injected"


def test_the_lying_bytes_subclasses_do_lie() -> None:
    # Guards the tests below: on 3.12+ memoryview() itself is fooled by __buffer__.
    for lying in (_LyingBytes(b"real"), _LyingBytearray(b"real")):
        assert bytes(lying) != b"real"
        assert lying[:] != b"real"
        if sys.version_info >= (3, 12):
            assert memoryview(lying).tobytes() != b"real"


def test_bytes_subclass_bodies_send_their_real_contents() -> None:
    body = (
        simple_email().html(_LyingBytes(b"<p>real</p>")).text(_LyingBytes(b"real"))
    ).to_request_body()
    assert base64.b64decode(str(body["body"])) == b"<p>real</p>"
    assert base64.b64decode(str(body["plain_text"])) == b"real"


def test_bytes_subclass_attachments_send_their_real_contents() -> None:
    for data in (_LyingBytes(b"real"), _LyingBytearray(b"real"), memoryview(b"real")):
        attachment = Attachment.from_bytes("a.txt", data)
        assert base64.b64decode(attachment.data) == b"real"


def test_bytearray_subclass_bodies_send_their_real_contents() -> None:
    lying: Any = _LyingBytearray(b"<p>real</p>")
    body = simple_email().html(lying).to_request_body()
    assert base64.b64decode(str(body["body"])) == b"<p>real</p>"


def test_attachment_size_uses_the_real_contents() -> None:
    class Big(bytes):
        def __len__(self) -> int:
            return 0

    data = Big(b"x" * 8 * 1024 * 1024)
    with pytest.raises(ValidationError):
        Attachment.from_bytes("a.bin", data)


# ------------------------------------------------------------- send_at with a broken tzinfo


class _Zone(tzinfo):
    def __init__(self, offset: object) -> None:
        self._offset = offset

    def utcoffset(self, dt: datetime | None) -> Any:
        return self._offset

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "Z"


class _RaisingZone(_Zone):
    def utcoffset(self, dt: datetime | None) -> Any:
        raise OverflowError("boom")


@pytest.mark.parametrize(
    "zone",
    [
        _Zone(timedelta(hours=24)),
        _Zone(timedelta(hours=-24)),
        _Zone(timedelta(days=3)),
        _Zone("+05:00"),
        _Zone(3600),
        _Zone(1.5),
        _RaisingZone(None),
    ],
)
def test_send_at_rejects_a_broken_tzinfo(zone: tzinfo) -> None:
    with pytest.raises(ValidationError, match="send_at"):
        simple_email().send_at(datetime(2026, 1, 1, tzinfo=zone))


@pytest.mark.parametrize(
    "when",
    [
        datetime(1, 1, 1, 0, 0, 0, tzinfo=_Zone(timedelta(seconds=30))),
        datetime(9999, 12, 31, 23, 59, 59, tzinfo=_Zone(timedelta(seconds=-30))),
    ],
)
def test_send_at_out_of_range_in_utc_is_a_validation_error(when: datetime) -> None:
    with pytest.raises(ValidationError, match="out of range"):
        simple_email().send_at(when)


@pytest.mark.parametrize(
    ("when", "sent"),
    [
        (datetime(1, 1, 1, 12, tzinfo=_Zone(timedelta(hours=5))), "0001-01-01T12:00:00+05:00"),
        (
            datetime(9999, 12, 31, 1, tzinfo=_Zone(timedelta(hours=-5))),
            "9999-12-31T01:00:00-05:00",
        ),
        (
            datetime(2026, 1, 1, tzinfo=_Zone(timedelta(hours=23, minutes=59))),
            "2026-01-01T00:00:00+23:59",
        ),
    ],
)
def test_send_at_edges_that_fit(when: datetime, sent: str) -> None:
    assert simple_email().send_at(when).to_request_body()["send_at"] == sent


# ------------------------------------------------- objects that fake their type via __class__


def _fake(kind: type) -> Any:
    class Fake:
        @property  # type: ignore[misc]
        def __class__(self) -> type:  # pyright: ignore[reportIncompatibleMethodOverride]
            return kind

        def tobytes(self) -> bytes:
            return b"injected"

        def __str__(self) -> str:
            return "injected"

    fake = Fake()
    assert isinstance(fake, kind)  # isinstance() is fooled
    return fake


@pytest.mark.parametrize("kind", [bytes, bytearray, memoryview])
def test_attachment_data_that_fakes_its_type_is_rejected(kind: type) -> None:
    with pytest.raises(ValidationError, match="must be bytes"):
        Attachment.from_bytes("a.txt", _fake(kind))


def test_plain_bytes_rejects_a_fake_memoryview() -> None:
    from mailblaze_transactional._validation import plain_bytes

    with pytest.raises(ValidationError):
        plain_bytes(_fake(memoryview))
    assert plain_bytes(memoryview(b"real")) == b"real"


@pytest.mark.parametrize("kind", [bytes, bytearray, str])
def test_bodies_that_fake_their_type_are_rejected(kind: type) -> None:
    with pytest.raises(ValidationError, match="takes str or bytes"):
        simple_email().html(_fake(kind))


@pytest.mark.parametrize("kind", [str, int, float, bool])
def test_merge_tag_values_that_fake_their_type_are_rejected(kind: type) -> None:
    with pytest.raises(ValidationError, match="Merge tag values must be"):
        _template().merge_tags({"A": _fake(kind)})


def test_merge_tag_names_that_fake_their_type_are_rejected() -> None:
    with pytest.raises(ValidationError, match="Merge tag names"):
        _template().merge_tags({_fake(str): "v"})


@pytest.mark.parametrize("method", ["subject", "category", "template_id"])
def test_header_values_that_fake_their_type_are_rejected(method: str) -> None:
    with pytest.raises(ValidationError, match="must be a string"):
        getattr(Email(), method)(_fake(str))


def test_send_at_that_fakes_its_type_is_rejected() -> None:
    with pytest.raises(ValidationError, match="takes a datetime"):
        simple_email().send_at(_fake(datetime))
