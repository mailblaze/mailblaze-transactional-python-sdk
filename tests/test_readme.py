"""Run every Python example in the README and the package docstring against a fake transport."""

from __future__ import annotations

import ast
import asyncio
import re
import textwrap
from pathlib import Path
from typing import Any

import pytest

import mailblaze_transactional as mb
from _support import API_KEY, SEND_OK, FakeTransport, json_response
from mailblaze_transactional import HttpRequest, HttpResponse

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

_RECORD = {
    "email_uid": "uid-123",
    "to_email": "jane@example.com",
    "to_name": "Jane Doe",
    "from_email": "billing@example.com",
    "from_name": "Acme",
    "subject": "Your receipt",
    "body": "<p>Thanks for your order.</p>",
    "plain_text": "Thanks for your order.",
    "category": None,
    "send_at": "2026-11-16 2:36:59 PM",
    "status": "sent",
}


def _respond(request: HttpRequest) -> HttpResponse:
    assert request.all_headers()["Authorization"] == API_KEY
    path = request.url.split("/api", 1)[1].split("?", 1)[0]
    if request.method == "POST":
        return json_response(201, SEND_OK)
    if path == "/transactional":
        summary = {k: _RECORD[k] for k in ("email_uid", "to_email", "subject", "status")}
        data = {"count": "1", "total_pages": 1, "current_page": 1, "records": [summary]}
        return json_response(200, {"status": "success", "code": "000.000", "data": data})
    if path.startswith("/transactional/attachments/"):
        files = [{"name": "invoice.pdf", "data": "JVBERg=="}]
        return json_response(200, {"status": "success", "code": "000.000", "data": files})
    return json_response(200, {"status": "success", "code": "000.000", "data": {"record": _RECORD}})


class _Transport(FakeTransport):
    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return _respond(request)


@pytest.fixture
def fake_client(monkeypatch: pytest.MonkeyPatch) -> list[_Transport]:
    """Make ``Client(...)`` use a fake transport unless the example passes its own."""
    monkeypatch.setenv("MAILBLAZE_API_KEY", API_KEY)
    created: list[_Transport] = []
    real = mb.Client

    def client(*args: Any, **kwargs: Any) -> mb.Client:
        if kwargs.get("transport") is None:
            created.append(_Transport())
            kwargs["transport"] = created[-1]
        return real(*args, **kwargs)

    monkeypatch.setattr(mb, "Client", client)
    return created


def _readme_blocks() -> list[str]:
    return re.findall(r"^```python\n(.*?)^```$", README.read_text(encoding="utf-8"), re.M | re.S)


def _run(code: str, namespace: dict[str, Any]) -> None:
    compiled = compile(code, "<example>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    result = eval(compiled, namespace)  # noqa: S307 - our own documentation
    if asyncio.iscoroutine(result):
        asyncio.run(result)


def test_readme_examples_run(
    fake_client: list[_Transport], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not README.exists():
        pytest.skip("README is not available")
    blocks = _readme_blocks()
    assert len(blocks) >= 8
    real_client = type(mb.Client(API_KEY))
    real_from_path = mb.Attachment.from_path
    invoice = tmp_path / "invoice.pdf"
    invoice.write_bytes(b"%PDF-1.4 example")

    def from_path(path: str) -> mb.Attachment:
        assert path == "/tmp/invoice.pdf"
        return real_from_path(invoice)

    monkeypatch.setattr(mb.Attachment, "from_path", staticmethod(from_path))
    namespace: dict[str, Any] = {"__name__": "readme"}
    for block in blocks:
        if "class MyTransport" in block:
            # A sketch whose send() is left out: check it builds a client, in its own namespace.
            scratch = dict(namespace)
            _run(block, scratch)
            assert isinstance(scratch["client"], real_client)
            continue
        _run(block, namespace)

    sends = [r for t in fake_client for r in t.requests if r.method == "POST"]
    gets = [r for t in fake_client for r in t.requests if r.method == "GET"]
    assert len(sends) == 4  # first send, template, error handling, asyncio
    assert {r.url.split("/api", 1)[1] for r in gets} == {
        "/transactional?page=1&per_page=10",
        "/transactional/uid-123",
        "/transactional/attachments/uid-123",
    }
    assert namespace["data"] == b"%PDF"
    assert namespace["for_jane"].to_request_body()["cc"] == "ops@example.com"
    assert "cc" not in namespace["for_john"].to_request_body()
    attachments = namespace["email"].to_request_body()["attachments"]
    assert [a["name"] for a in attachments] == ["invoice.pdf", "notes.txt"]


def test_package_docstring_example_runs(fake_client: list[_Transport]) -> None:
    doc = mb.__doc__ or ""
    example = textwrap.dedent(doc.split("::", 1)[1])
    _run(example, {"__name__": "doc"})
    assert fake_client[0].requests[0].method == "POST"


def test_email_docstring_example_runs() -> None:
    doc = mb.Email.__doc__ or ""
    example = textwrap.dedent(doc.split("::", 1)[1].lstrip("\n").split("\n\n", 1)[0])
    namespace: dict[str, Any] = {"Email": mb.Email}
    _run(example, namespace)
    assert namespace["a"].to_request_body()["to_email"] == "a@example.com"
    assert namespace["b"].to_request_body()["to_email"] == "b@example.com"
