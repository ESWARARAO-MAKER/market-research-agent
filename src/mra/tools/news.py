"""get_news: recent headlines that mention a company."""

from __future__ import annotations

from datetime import datetime, timedelta

from mra.models import NewsItem, Source, ToolResult
from mra.sources import gnews
from mra.sources.http import SourceError
from mra.sources.news import fetch_news
from mra.tools.context import ToolContext, clamp, find_company

MAX_ITEMS = 10
# GNews allows only 100 calls a day, so an answer is kept for six hours.
CACHE_TIME = timedelta(hours=6)
# An empty answer may only mean the index has not caught up yet, so it is kept briefly.
EMPTY_CACHE_TIME = timedelta(minutes=10)
# After a failure the news source is not asked again for a while, so questions do not
# each wait for a source that is down or rate limiting this system.
UNAVAILABLE_KEY = "news:unavailable"
UNAVAILABLE_TIME = timedelta(minutes=5)

DEFINITION = {
    "name": "get_news",
    "description": (
        "List recent news headlines from Indian publishers that mention a company, "
        "newest first, up to 10 items. Returns the date, publisher, headline and link "
        "only, not the article text. News can be wrong or speculative: when it matters, "
        "confirm with get_announcements and say which items are confirmed by a filing."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "NSE symbol, e.g. 'RELIANCE'"},
            "days": {"type": "integer", "description": "How many days back to look, 1 to 30"},
        },
        "required": ["symbol", "days"],
        "additionalProperties": False,
    },
}


def _to_cache(items: list[NewsItem]) -> list[dict[str, str]]:
    return [
        {
            "title": n.title,
            "url": n.url,
            "publisher": n.publisher,
            "published_at": n.published_at.isoformat(),
        }
        for n in items
    ]


def _from_cache(payload: list[dict[str, str]]) -> list[NewsItem]:
    return [
        NewsItem(
            title=row["title"],
            url=row["url"],
            publisher=row["publisher"],
            published_at=datetime.fromisoformat(row["published_at"]),
        )
        for row in payload
    ]


def _fetch(ctx: ToolContext, company_name: str, days: int) -> list[NewsItem]:
    """GNews when a key is set (counting each call against the daily limit), else GDELT."""
    if not ctx.gnews_api_key:
        return fetch_news(ctx.fetcher, company_name, days, limit=MAX_ITEMS)
    today = ctx.now().date()
    if ctx.repo.api_calls("gnews", today) >= gnews.DAILY_LIMIT:
        raise SourceError(
            f"the daily limit of {gnews.DAILY_LIMIT} GNews calls is used up; it resets at 00:00 UTC"
        )
    ctx.repo.count_api_call("gnews", today)  # counted before the call: a failed call still counts
    return gnews.fetch_news(
        ctx.fetcher, ctx.gnews_api_key, company_name, days, ctx.now(), limit=MAX_ITEMS
    )


def _fetch_unless_recently_failed(ctx: ToolContext, company_name: str, days: int) -> list[NewsItem]:
    recent_failure = ctx.repo.cache_get(UNAVAILABLE_KEY, ctx.now())
    if recent_failure is not None:
        raise SourceError(f"the news source failed a moment ago ({recent_failure['reason']})")
    try:
        return _fetch(ctx, company_name, days)
    except SourceError as exc:
        ctx.repo.cache_set(UNAVAILABLE_KEY, {"reason": str(exc)}, ctx.now(), UNAVAILABLE_TIME)
        raise


def run(ctx: ToolContext, symbol: str, days: int) -> ToolResult:
    company = find_company(ctx, symbol)
    if isinstance(company, ToolResult):
        return company
    days = clamp(days, 1, 30)

    cache_key = f"news:{company.symbol}:{days}"
    cached = ctx.repo.cache_get(cache_key, ctx.now())
    if cached is not None:
        news = _from_cache(cached)
    else:
        news = _fetch_unless_recently_failed(ctx, company.name, days)
        ttl = CACHE_TIME if news else EMPTY_CACHE_TIME
        ctx.repo.cache_set(cache_key, _to_cache(news), ctx.now(), ttl)

    if not news:
        searched = Source(
            kind="search",
            title=f"News search for {company.symbol}, last {days} days",
            url="",
            publisher="this system",
        )
        return ToolResult(
            summary=f"No news headlines were found for {company.name} in the last {days} days.",
            items=[(searched, f"The news search found no headlines for {company.symbol}.")],
        )
    items = []
    for n in news[:MAX_ITEMS]:
        source = Source(
            kind="news",
            title=n.title,
            url=n.url,
            publisher=n.publisher,
            published_at=n.published_at.date(),
        )
        items.append((source, f"{n.published_at:%Y-%m-%d} | {n.publisher} | {n.title} | {n.url}"))
    return ToolResult(
        summary=f"{len(items)} news headline(s) about {company.name} in the last {days} days:",
        items=items,
    )
