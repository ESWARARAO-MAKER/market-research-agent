"""What every tool needs to do its work."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from mra.db.repo import Repo
from mra.models import Company, ToolResult
from mra.rag.embed import Embedder
from mra.sources.http import Fetcher


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class ToolContext:
    repo: Repo
    fetcher: Fetcher
    now: Callable[[], datetime] = utc_now
    embedder: Embedder | None = None  # needed only by search_filings
    gnews_api_key: str | None = None  # without it, news comes from GDELT


def find_company(ctx: ToolContext, symbol: str) -> Company | ToolResult:
    """Look up a symbol. On failure, return an error the model can act on."""
    company = ctx.repo.get_company(symbol.strip().upper())
    if company is None:
        return ToolResult(
            summary=(
                f"No NSE company has the symbol '{symbol}'. "
                "Call resolve_company with the company name to find the right symbol."
            ),
            is_error=True,
        )
    return company


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))
