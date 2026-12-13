"""search_filings: look inside a company's annual reports."""

from __future__ import annotations

from mra.models import Source, ToolResult
from mra.rag.search import search
from mra.tools.context import ToolContext, find_company

DEFINITION = {
    "name": "search_filings",
    "description": (
        "Search inside the annual reports of one company. Use this for questions about "
        "strategy, risks, management commentary, segment results, or figures the company "
        "reports about itself. Returns up to 6 passages with PDF page numbers. "
        "fiscal_year is the year the fiscal year ENDS (FY2025-26 is 2026); pass null to "
        "search every year available. Only companies whose reports have been loaded can be "
        "searched; if the company is not loaded, the error lists the ones that are."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "NSE symbol, e.g. 'INFY'"},
            "query": {
                "type": "string",
                "description": "What to look for, in words likely to appear in the report",
            },
            "fiscal_year": {
                "type": ["integer", "null"],
                "description": "Year the fiscal year ends, e.g. 2026; null for all years",
            },
        },
        "required": ["symbol", "query", "fiscal_year"],
        "additionalProperties": False,
    },
}

READING_NOTE = (
    "Page numbers are PDF page numbers, which can differ from the numbers printed on the "
    "pages. Tables are read as plain text, so check units (for example crore or million) "
    "and column headings in the passage before quoting a figure."
)


def _loaded_reports(ctx: ToolContext) -> dict[str, list[int]]:
    loaded: dict[str, list[int]] = {}
    for doc in ctx.repo.list_documents():
        loaded.setdefault(doc.symbol, []).append(doc.fiscal_year)
    return loaded


def run(ctx: ToolContext, symbol: str, query: str, fiscal_year: int | None) -> ToolResult:
    company = find_company(ctx, symbol)
    if isinstance(company, ToolResult):
        return company
    if ctx.embedder is None:
        return ToolResult(summary="Searching annual reports is not set up here.", is_error=True)

    loaded = _loaded_reports(ctx)
    if company.symbol not in loaded:
        names = ", ".join(f"{s} (FY{', FY'.join(map(str, sorted(y)))})" for s, y in loaded.items())
        return ToolResult(
            summary=(
                f"No annual report for {company.name} has been loaded, so it cannot be searched. "
                f"Reports are loaded for: {names or 'no company yet'}."
            ),
            is_error=True,
        )
    years = sorted(loaded[company.symbol])
    if fiscal_year is not None and fiscal_year not in years:
        return ToolResult(
            summary=(
                f"No FY{fiscal_year} report for {company.name} has been loaded. "
                f"Loaded: FY{', FY'.join(map(str, years))}."
            ),
            is_error=True,
        )

    hits = search(ctx.repo, ctx.embedder, company.symbol, query, fiscal_year)
    if not hits:
        record = Source(
            kind="search",
            title=f"Search of {company.symbol} annual reports for '{query}'",
            url="",
            publisher="this system",
        )
        return ToolResult(
            summary=f"No passage in the {company.name} annual report matched '{query}'.",
            items=[(record, f"The search found no passages for '{query}'.")],
        )

    items = []
    for hit in hits:
        locator = f"PDF page {hit.page}"
        source = Source(
            kind="filing",
            title=f"{hit.title}, {locator}",
            url=f"{hit.url}#page={hit.page}",
            publisher=company.name,
            locator=locator,
        )
        items.append((source, f"{hit.title} | {locator} | {hit.text}"))
    return ToolResult(
        summary=(
            f"{len(items)} passage(s) from the {company.name} annual report matching "
            f"'{query}', best first. {READING_NOTE}"
        ),
        items=items,
    )
