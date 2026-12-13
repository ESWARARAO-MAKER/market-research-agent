"""Shared test helpers. No test here touches the network or a real database."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from mra.db.memory import MemoryRepo
from mra.sources import nse
from mra.sources.http import Fetcher
from mra.tools.context import ToolContext

FIXTURES = Path(__file__).parent / "fixtures"

# The saved files were captured on this day; tests pin "now" to it.
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_fetcher(handler) -> Fetcher:
    """A Fetcher whose requests are answered by `handler` and that never sleeps."""
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Fetcher("test-agent", client=client, sleep=lambda _: None)


@pytest.fixture
def repo() -> MemoryRepo:
    repo = MemoryRepo()
    repo.upsert_companies(nse.parse_equity_list(fixture_text("equity_list.csv")))
    return repo


@pytest.fixture
def ctx(repo: MemoryRepo) -> ToolContext:
    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request to {request.url}")

    return ToolContext(repo=repo, fetcher=make_fetcher(no_network), now=lambda: NOW)
