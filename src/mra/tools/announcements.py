"""get_announcements: what a company has filed with the exchange recently."""

from __future__ import annotations

from datetime import datetime, timedelta

from mra.models import Source, ToolResult
from mra.sources.nse import IST
from mra.tools.context import ToolContext, clamp, find_company

MAX_ITEMS = 10
MAX_DESCRIPTION = 300

DEFINITION = {
    "name": "get_announcements",
    "description": (
        "List the announcements a company has filed with the NSE in the last N days: "
        "board meeting outcomes, press releases, results, legal updates and similar. "
        "These are official filings and are the most reliable source for what a company "
        "has said. Returns date, subject, a short description and a link to the filing, "
        "newest first, up to 10 items."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "NSE symbol, e.g. 'GLENMARK'"},
            "days": {"type": "integer", "description": "How many days back to look, 1 to 90"},
        },
        "required": ["symbol", "days"],
        "additionalProperties": False,
    },
}


def _coverage(ctx: ToolContext, since: datetime) -> tuple[str, list[tuple[Source, str]]]:
    """Warn when the stored records begin after the start of the window that was asked for.

    Returns a note for the summary and a citable record, so the model can cite its statement
    about coverage instead of attaching it to an unrelated filing.
    """
    start = ctx.repo.announcements_start()
    if start is None or start <= since:
        return "", []
    first_day = f"{start.astimezone(IST):%Y-%m-%d}"
    note = (
        f"\nNOTE: this system only holds announcements from {first_day} onward, so there may "
        "be older filings in the window that are not listed. Do not say the company filed "
        "only these."
    )
    record = Source(
        kind="coverage",
        title="Coverage of the stored NSE announcements",
        url="",
        publisher="this system",
    )
    return note, [(record, f"Stored announcements begin on {first_day}; nothing earlier is held.")]


def run(ctx: ToolContext, symbol: str, days: int) -> ToolResult:
    company = find_company(ctx, symbol)
    if isinstance(company, ToolResult):
        return company
    days = clamp(days, 1, 90)
    since = ctx.now() - timedelta(days=days)
    found = ctx.repo.list_announcements(company.symbol, since=since, limit=MAX_ITEMS)
    coverage, coverage_items = _coverage(ctx, since)
    if not found:
        searched = Source(
            kind="search",
            title=f"Search of stored NSE announcements for {company.symbol}, last {days} days",
            url="",
            publisher="this system",
        )
        return ToolResult(
            summary=(
                f"No NSE announcements are stored for {company.name} in the last {days} days. "
                "This can mean the company filed nothing, or that the filing is older than "
                "this system's records."
                f"{coverage}"
            ),
            items=[
                (searched, f"The search found no announcements for {company.symbol}."),
                *coverage_items,
            ],
        )
    items = []
    for a in found:
        published = a.published_at.astimezone(IST)
        description = a.description
        if len(description) > MAX_DESCRIPTION:
            description = description[: MAX_DESCRIPTION - 1].rstrip() + "…"
        source = Source(
            kind="announcement",
            title=a.subject,
            url=a.url,
            publisher="NSE",
            published_at=published.date(),
        )
        items.append((source, f"{published:%Y-%m-%d} | {a.subject} | {description} | {a.url}"))
    return ToolResult(
        summary=(
            f"{len(items)} NSE announcement(s) from {company.name} in the last {days} days:"
            f"{coverage}"
        ),
        items=[*items, *coverage_items],
    )
