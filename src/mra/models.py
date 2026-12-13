"""Data shapes shared by sources, the database layer and tools."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime


@dataclass(frozen=True)
class Company:
    symbol: str  # NSE symbol, e.g. "RELIANCE"
    name: str
    isin: str


@dataclass(frozen=True)
class Announcement:
    company_name: str
    symbol: str | None  # None when the name could not be matched to a listed company
    subject: str
    description: str
    url: str
    published_at: datetime


@dataclass(frozen=True)
class DailyPrice:
    symbol: str
    day: date
    prev_close: float
    open: float
    high: float
    low: float
    close: float
    volume: int
    delivery_pct: float | None


@dataclass(frozen=True)
class NewsItem:
    title: str
    url: str
    publisher: str
    published_at: datetime


@dataclass(frozen=True)
class Source:
    """One piece of evidence the agent may cite."""

    kind: str  # "announcement" | "news" | "price" | "filing"
    title: str
    url: str
    publisher: str
    published_at: date | None = None
    locator: str | None = None  # e.g. "page 142" for filings
    id: str = ""  # "S1", "S2", ... assigned by the agent, unique within one run


@dataclass(frozen=True)
class Document:
    """One report file that has been read into the database."""

    symbol: str
    doc_type: str  # "annual_report"
    fiscal_year: int  # the year the fiscal year ends in: FY2025-26 is 2026
    title: str
    url: str
    sha256: str  # fingerprint of the file, so the same file is never read twice


@dataclass(frozen=True)
class NewPassage:
    """A passage about to be stored: text from one page plus its embedding."""

    page: int  # PDF page number, counted from 1 (not the number printed on the page)
    text: str
    embedding: list[float]


@dataclass(frozen=True)
class PassageHit:
    """A stored passage returned by a search."""

    passage_id: int
    symbol: str
    fiscal_year: int
    title: str
    url: str
    page: int
    text: str


@dataclass(frozen=True)
class SpanRecord:
    """One timed step of a run: a model call, a tool call or the citation check."""

    kind: str  # "model" | "tool" | "verify"
    name: str
    started_at: datetime
    duration_ms: int
    input: dict | None = None
    output: dict | None = None
    error: str | None = None


@dataclass(frozen=True)
class RunRecord:
    id: str
    question: str
    answer: str | None
    status: str  # "ok" | "refused" | "error" | "budget"
    model: str
    effort: str
    input_tokens: int  # tokens not served from the cache
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int
    created_at: datetime


@dataclass
class ToolResult:
    """What a tool gives back: a summary line plus one line of text per source."""

    summary: str
    items: list[tuple[Source, str]] = field(default_factory=list)
    is_error: bool = False

    def render(self, first_id: int = 1) -> tuple[str, list[Source]]:
        """Return the text shown to the model and the sources with ids assigned.

        Ids are assigned here, by the caller's numbering, so that two tools in the
        same run can never produce the same id.
        """
        lines = [self.summary]
        sources: list[Source] = []
        for offset, (source, text) in enumerate(self.items):
            numbered = replace(source, id=f"S{first_id + offset}")
            sources.append(numbered)
            lines.append(f"[{numbered.id}] {text}")
        return "\n".join(lines), sources
