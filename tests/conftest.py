from __future__ import annotations

from collections.abc import Iterator

import pytest

from _support import API_KEY, FakeTransport
from mailblaze_transactional import Client


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def client(transport: FakeTransport) -> Iterator[Client]:
    with Client(API_KEY, transport=transport, retry_delay_ms=0) as c:
        yield c
