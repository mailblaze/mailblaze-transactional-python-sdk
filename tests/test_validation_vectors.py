"""Accept/reject tables for addresses, single-line header values and attachment filenames.

The tables in ``vectors/validation.json`` list each input, whether it is accepted, the value that
is sent, or the exact error message.

The checks use ``unicodedata`` categories. Python's Unicode database version can differ from
other Unicode-aware tools for newly assigned characters, so the tables only use characters whose
category has been stable for many Unicode versions.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import NotRequired, TypedDict

import pytest

from mailblaze_transactional import Attachment, Email, ValidationError


class Vector(TypedDict):
    input: str
    ok: bool
    value: NotRequired[str]
    error: NotRequired[str]


def _load() -> dict[str, list[Vector]]:
    path = Path(__file__).parent / "vectors" / "validation.json"
    data: dict[str, list[Vector]] = json.loads(path.read_text(encoding="utf-8"))
    return data


VECTORS = _load()


def _ids(vectors: list[Vector]) -> list[str]:
    return [ascii(v["input"])[:60] for v in vectors]


ADDRESS_SETTERS: dict[str, tuple[str, Callable[[str], dict[str, object]]]] = {
    "to": (
        "Recipient email",
        lambda a: (
            Email().to(a, "N").from_("b@example.com", "B").subject("S").html("x").to_request_body()
        ),
    ),
    "from": (
        "From email",
        lambda a: (
            Email().to("a@example.com", "N").from_(a, "B").subject("S").html("x").to_request_body()
        ),
    ),
    "reply_to": (
        "Reply-to email",
        lambda a: (
            Email()
            .to("a@example.com", "N")
            .from_("b@example.com", "B")
            .subject("S")
            .html("x")
            .reply_to(a)
            .to_request_body()
        ),
    ),
    "cc": (
        "Cc email",
        lambda a: (
            Email()
            .to("a@example.com", "N")
            .from_("b@example.com", "B")
            .subject("S")
            .html("x")
            .cc(a)
            .to_request_body()
        ),
    ),
    "bcc": (
        "Bcc email",
        lambda a: (
            Email()
            .to("a@example.com", "N")
            .from_("b@example.com", "B")
            .subject("S")
            .html("x")
            .bcc(a)
            .to_request_body()
        ),
    ),
}
ADDRESS_FIELD = {
    "to": "to_email",
    "from": "from_email",
    "reply_to": "reply_to_email",
    "cc": "cc",
    "bcc": "bcc",
}


@pytest.mark.parametrize("setter", sorted(ADDRESS_SETTERS))
@pytest.mark.parametrize("vector", VECTORS["emails"], ids=_ids(VECTORS["emails"]))
def test_email_addresses(vector: Vector, setter: str) -> None:
    label, build = ADDRESS_SETTERS[setter]
    if vector["ok"]:
        assert build(vector["input"])[ADDRESS_FIELD[setter]] == vector.get("value", "")
    else:
        with pytest.raises(ValidationError) as caught:
            build(vector["input"])
        assert str(caught.value) == vector.get("error", "").replace("Recipient email", label)
        assert caught.value.http_status is None


HEADER_SETTERS: dict[str, tuple[str, str, Callable[[Email, str], Email]]] = {
    "subject": ("Subject", "subject", lambda e, v: e.subject(v)),
    "to name": ("Recipient name", "to_name", lambda e, v: e.to("a@example.com", v)),
    "from name": ("From name", "from_name", lambda e, v: e.from_("b@example.com", v)),
    "reply-to name": (
        "Reply-to name",
        "reply_to_name",
        lambda e, v: e.reply_to("c@example.com", v),
    ),
    "category": ("Category", "category", lambda e, v: e.category(v)),
}


def _base() -> Email:
    return Email().to("a@example.com", "A").from_("b@example.com", "B").subject("S")


@pytest.mark.parametrize("setter", sorted(HEADER_SETTERS))
@pytest.mark.parametrize("vector", VECTORS["headers"], ids=_ids(VECTORS["headers"]))
def test_header_values(vector: Vector, setter: str) -> None:
    label, field, apply = HEADER_SETTERS[setter]
    if vector["ok"]:
        body = apply(_base(), vector["input"]).html("x").to_request_body()
        assert body[field] == vector.get("value", "")
    else:
        with pytest.raises(ValidationError) as caught:
            apply(_base(), vector["input"])
        assert str(caught.value) == vector.get("error", "").replace("Subject", label, 1)


@pytest.mark.parametrize("vector", VECTORS["headers"], ids=_ids(VECTORS["headers"]))
def test_template_id_follows_header_rules(vector: Vector) -> None:
    if vector["ok"]:
        body = _base().template_id(vector["input"]).to_request_body()
        assert body["template_id"] == vector.get("value", "")
    else:
        with pytest.raises(ValidationError) as caught:
            _base().template_id(vector["input"])
        assert str(caught.value) == vector.get("error", "").replace("Subject", "Template id", 1)


@pytest.mark.parametrize("vector", VECTORS["filenames"], ids=_ids(VECTORS["filenames"]))
def test_attachment_filenames(vector: Vector) -> None:
    if vector["ok"]:
        assert Attachment.from_bytes(vector["input"], b"x").name == vector.get("value", "")
    else:
        with pytest.raises(ValidationError) as caught:
            Attachment.from_bytes(vector["input"], b"x")
        assert str(caught.value) == vector.get("error", "")


def test_tables_cover_the_documented_cases() -> None:
    headers = {v["input"]: v for v in VECTORS["headers"]}
    # Direction marks are allowed in header values...
    assert headers["\u200e\u200f\u061c Jane"]["ok"]
    # ...but not in filenames.
    names = {v["input"]: v for v in VECTORS["filenames"]}
    assert not names["invoice\u200e.pdf"]["ok"]
    assert not names["invoice\u200f.pdf"]["ok"]
    assert not names["invoice\u061c.pdf"]["ok"]
    assert len(VECTORS["emails"]) > 80


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: Email().subject("Hi \ud800"), "Subject must be valid UTF-8"),
        (lambda: Email().to("a@example.com", "J\udcffne"), "Recipient name must be valid UTF-8"),
        (lambda: Email().from_("a@example.com", "\udc80"), "From name must be valid UTF-8"),
        (lambda: Email().reply_to("a@example.com", "\ud800"), "Reply-to name must be valid UTF-8"),
        (lambda: Email().category("\udcfe"), "Category must be valid UTF-8"),
        (lambda: Email().html("<p>\udcc3</p>"), "html() must be valid UTF-8"),
        (lambda: Email().text("caf\udce9"), "text() must be valid UTF-8"),
        (lambda: Email().html(b"<p>\xc3\x28</p>"), "html() must be valid UTF-8"),
        (lambda: Email().text(b"caf\xe9"), "text() must be valid UTF-8"),
        (lambda: Email().merge_tags({"NAME": "\udcff"}), "Merge tag value must be valid UTF-8"),
        (
            lambda: Attachment.from_bytes("inv\udcffoice.pdf", b"x"),
            "Attachment filename must be valid UTF-8",
        ),
    ],
)
def test_lone_surrogates_are_rejected(build: Callable[[], object], message: str) -> None:
    with pytest.raises(
        ValidationError, match=f"^{message.replace('(', '[(]').replace(')', '[)]')}$"
    ):
        build()


def test_non_string_values_are_rejected() -> None:
    with pytest.raises(ValidationError, match="Subject must be a string"):
        Email().subject(123)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="Attachment filename must be a string"):
        Attachment.from_bytes(None, b"x")  # type: ignore[arg-type]
