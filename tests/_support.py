"""Shared helpers for the tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from mailblaze_transactional import Email, HttpRequest, HttpResponse

API_KEY = "test-key-0123456789abcdef"


def json_response(
    status: int, payload: object, headers: dict[str, str] | None = None
) -> HttpResponse:
    return HttpResponse(
        status=status,
        headers={"content-type": "application/json", **(headers or {})},
        body=json.dumps(payload).encode("utf-8"),
    )


SEND_OK = {"status": "success", "code": "000.000", "email_uid": "uid-123", "warning": None}

Step = HttpResponse | BaseException | Callable[[HttpRequest], HttpResponse]


class NoResponseQueued(BaseException):
    """Not an Exception, so the client does not wrap it and the test fails loudly."""


@dataclass
class FakeTransport:
    """Replays queued responses or exceptions and records every request."""

    steps: list[Step] = field(default_factory=list[Step])
    requests: list[HttpRequest] = field(default_factory=list[HttpRequest])
    closed: int = 0

    def queue(self, *steps: Step) -> FakeTransport:
        self.steps.extend(steps)
        return self

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.steps:
            raise NoResponseQueued(request.method + " " + request.url)
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, HttpResponse):
            return step
        return step(request)

    def close(self) -> None:
        self.closed += 1

    def json_body(self, index: int = -1) -> dict[str, object]:
        body = self.requests[index].body
        assert body is not None
        decoded: dict[str, object] = json.loads(body)
        return decoded


def simple_email() -> Email:
    return (
        Email()
        .to("jane@example.com", "Jane Doe")
        .from_("billing@example.com", "Acme")
        .subject("Your receipt")
        .html("<p>Thanks</p>")
    )
