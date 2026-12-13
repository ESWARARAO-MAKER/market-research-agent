"""get_market_data: end-of-day price facts for one company over a period."""

from __future__ import annotations

from datetime import timedelta

from mra.models import Source, ToolResult
from mra.sources.nse import IST, bhavcopy_url
from mra.tools.context import ToolContext, find_company

PERIOD_DAYS = {"1mo": 31, "6mo": 183, "1y": 366, "5y": 1830}

DEFINITION = {
    "name": "get_market_data",
    "description": (
        "Get end-of-day share price facts for a company from NSE daily data: the latest "
        "close and its change from the previous close, the change over the chosen period, "
        "the period's high and low, average daily volume and the latest delivery "
        "percentage. Prices are end of day, not live. The result states how many trading "
        "days of data it covers, which can be fewer than the period asked for."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "NSE symbol, e.g. 'TCS'"},
            "period": {"type": "string", "enum": list(PERIOD_DAYS)},
        },
        "required": ["symbol", "period"],
        "additionalProperties": False,
    },
}


def _percent(new: float, old: float) -> str:
    if old == 0:
        return "n/a"
    return f"{(new - old) / old * 100:+.2f}%"


def run(ctx: ToolContext, symbol: str, period: str) -> ToolResult:
    company = find_company(ctx, symbol)
    if isinstance(company, ToolResult):
        return company
    if period not in PERIOD_DAYS:
        return ToolResult(
            summary=f"Unknown period '{period}'. Use one of: {', '.join(PERIOD_DAYS)}.",
            is_error=True,
        )

    today = ctx.now().astimezone(IST).date()
    history = ctx.repo.price_history(
        company.symbol, since=today - timedelta(days=PERIOD_DAYS[period])
    )
    if not history:
        return ToolResult(
            summary=(
                f"No price data is stored for {company.name} ({company.symbol}) "
                f"in the last {period}."
            ),
            is_error=True,
        )

    first, latest = history[0], history[-1]
    delivery = f"{latest.delivery_pct:.2f}%" if latest.delivery_pct is not None else "n/a"
    text = (
        f"{latest.day:%Y-%m-%d} close ₹{latest.close:,.2f} "
        f"({_percent(latest.close, latest.prev_close)} vs previous close "
        f"₹{latest.prev_close:,.2f}) | "
        f"change since {first.day:%Y-%m-%d}: {_percent(latest.close, first.close)} "
        f"(from ₹{first.close:,.2f}) | "
        f"period high ₹{max(p.high for p in history):,.2f}, "
        f"low ₹{min(p.low for p in history):,.2f} | "
        f"average daily volume {sum(p.volume for p in history) // len(history):,} shares | "
        f"latest delivery {delivery}"
    )
    source = Source(
        kind="price",
        title=f"NSE end-of-day prices for {company.symbol}, {first.day} to {latest.day}",
        url=bhavcopy_url(latest.day),
        publisher="NSE",
        published_at=latest.day,
    )
    return ToolResult(
        summary=(
            f"End-of-day prices for {company.name} ({company.symbol}), requested period "
            f"{period}, covering {len(history)} trading day(s) of stored data:"
        ),
        items=[(source, text)],
    )
