"""resolve_company: turn a name or ticker typed by a person into NSE symbols."""

from __future__ import annotations

from mra.models import Company, ToolResult
from mra.sources.nse import normalise_name
from mra.tools.context import ToolContext

MAX_MATCHES = 5

DEFINITION = {
    "name": "resolve_company",
    "description": (
        "Find NSE-listed companies that match a name or ticker symbol. Call this first "
        "whenever the user names a company and you do not already have its exact NSE "
        "symbol. Returns up to 5 candidates with symbol and full name, best match first. "
        "If several are plausible, ask the user which one they mean."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Company name or ticker, e.g. 'HDFC Bank'"}
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}


def score(query: str, company: Company) -> int:
    """How well a company matches the query. 0 means no match."""
    q = normalise_name(query)
    if not q:
        return 0
    symbol = company.symbol.lower()
    name = normalise_name(company.name)
    compact = q.replace(" ", "")
    if compact == symbol:
        return 100
    if q == name or f"{q} limited" == name:
        return 95
    name_words = name.split()
    query_words = q.split()
    if name_words[: len(query_words)] == query_words:
        return 85  # the name starts with the query: "tata steel" -> "tata steel limited"
    if all(any(w.startswith(qw) for w in name_words) for qw in query_words):
        return 70  # every query word starts some word of the name
    if symbol.startswith(compact) and len(compact) >= 3:
        return 60
    if q in name:
        return 50
    return 0


EXACT_SYMBOL = 100


def rank_scored(query: str, companies: list[Company]) -> list[tuple[int, Company]]:
    scored = [(score(query, c), c) for c in companies]
    matches = [(s, c) for s, c in scored if s > 0]
    # Best score first; among equals, the shorter name is the closer match.
    matches.sort(key=lambda pair: (-pair[0], len(pair[1].name), pair[1].symbol))
    return matches[:MAX_MATCHES]


def rank(query: str, companies: list[Company]) -> list[Company]:
    return [c for _, c in rank_scored(query, companies)]


def run(ctx: ToolContext, query: str) -> ToolResult:
    scored = rank_scored(query, ctx.repo.all_companies())
    matches = [c for _, c in scored]
    if not matches:
        return ToolResult(
            summary=(
                f"No NSE-listed company matches '{query}'. "
                "Try a different spelling or the official company name."
            ),
            is_error=True,
        )
    if scored[0][0] == EXACT_SYMBOL:
        best = matches[0]
        text = f"Exact symbol match for '{query}': {best.symbol} | {best.name}"
        if len(matches) > 1:
            others = "\n".join(f"{c.symbol} | {c.name}" for c in matches[1:])
            text += (
                "\nOther companies with similar names (only use them if the user clearly "
                f"meant one of them):\n{others}"
            )
        return ToolResult(summary=text)
    lines = [f"{c.symbol} | {c.name}" for c in matches]
    return ToolResult(summary=f"Matches for '{query}', best first:\n" + "\n".join(lines))
