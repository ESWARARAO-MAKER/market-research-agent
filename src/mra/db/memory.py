"""In-memory `Repo` used by tests. It follows the same rules as the PostgreSQL one."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from mra.models import (
    Announcement,
    Company,
    DailyPrice,
    Document,
    NewPassage,
    PassageHit,
    RunRecord,
    SpanRecord,
)
from mra.rag.terms import query_terms
from mra.sources.nse import IST


class MemoryRepo:
    def __init__(self) -> None:
        self._companies: dict[str, Company] = {}
        self._announcements: dict[str, Announcement] = {}
        self._prices: dict[tuple[str, date], DailyPrice] = {}
        self._cache: dict[str, tuple[Any, datetime]] = {}
        self._documents: list[Document] = []
        self._api_calls: dict[tuple[str, date], int] = {}
        self._passages: list[
            tuple[int, int, NewPassage]
        ] = []  # (passage id, document index, passage)
        self.runs: dict[str, RunRecord] = {}
        self.spans: dict[str, list[SpanRecord]] = {}

    def init_schema(self) -> None:
        pass

    def close(self) -> None:
        pass

    def upsert_companies(self, companies: list[Company]) -> int:
        for company in companies:
            self._companies[company.symbol] = company
        return len(companies)

    def all_companies(self) -> list[Company]:
        return list(self._companies.values())

    def get_company(self, symbol: str) -> Company | None:
        return self._companies.get(symbol)

    def add_announcements(self, items: list[Announcement]) -> int:
        new = 0
        for item in items:
            if item.url not in self._announcements:
                self._announcements[item.url] = item
                new += 1
        return new

    def list_announcements(self, symbol: str, since: datetime, limit: int) -> list[Announcement]:
        matches = [
            a
            for a in self._announcements.values()
            if a.symbol == symbol and a.published_at >= since
        ]
        matches.sort(key=lambda a: a.published_at, reverse=True)
        return matches[:limit]

    def announcements_start(self) -> datetime | None:
        times = [a.published_at for a in self._announcements.values()]
        return min(times) if times else None

    def upsert_prices(self, prices: list[DailyPrice]) -> int:
        for price in prices:
            self._prices[(price.symbol, price.day)] = price
        return len(prices)

    def price_history(self, symbol: str, since: date) -> list[DailyPrice]:
        matches = [p for p in self._prices.values() if p.symbol == symbol and p.day >= since]
        return sorted(matches, key=lambda p: p.day)

    def price_days(self) -> set[date]:
        return {day for _, day in self._prices}

    def api_calls(self, provider: str, day: date) -> int:
        return self._api_calls.get((provider, day), 0)

    def count_api_call(self, provider: str, day: date) -> None:
        self._api_calls[(provider, day)] = self.api_calls(provider, day) + 1

    def has_document(self, sha256: str) -> bool:
        return any(d.sha256 == sha256 for d in self._documents)

    def add_document(self, doc: Document, passages: list[NewPassage]) -> int:
        if self.has_document(doc.sha256):
            raise ValueError("document already stored")
        index = len(self._documents)
        self._documents.append(doc)
        for passage in passages:
            self._passages.append((len(self._passages) + 1, index, passage))
        return len(passages)

    def list_documents(self) -> list[Document]:
        return sorted(self._documents, key=lambda d: (d.symbol, d.fiscal_year))

    def _candidates(self, symbol: str, fiscal_year: int | None) -> list[PassageHit]:
        hits = []
        for passage_id, index, passage in self._passages:
            doc = self._documents[index]
            if doc.symbol == symbol and fiscal_year in (None, doc.fiscal_year):
                hits.append(
                    PassageHit(
                        passage_id,
                        doc.symbol,
                        doc.fiscal_year,
                        doc.title,
                        doc.url,
                        passage.page,
                        passage.text,
                    )
                )
        return hits

    def search_by_vector(
        self, symbol: str, embedding: list[float], fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        vectors = {pid: p.embedding for pid, _, p in self._passages}

        def similarity(hit: PassageHit) -> float:
            return sum(a * b for a, b in zip(embedding, vectors[hit.passage_id], strict=True))

        ranked = sorted(self._candidates(symbol, fiscal_year), key=similarity, reverse=True)
        return ranked[:limit]

    def search_by_text(
        self, symbol: str, query: str, fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        terms = query_terms(query)
        scored = []
        for hit in self._candidates(symbol, fiscal_year):
            words = set(query_terms(hit.text))
            matched = sum(1 for t in terms if t in words)
            if matched:
                scored.append((matched, hit))
        scored.sort(key=lambda pair: (-pair[0], pair[1].passage_id))
        return [hit for _, hit in scored[:limit]]

    def cache_get(self, key: str, now: datetime) -> Any | None:
        entry = self._cache.get(key)
        if entry is None or entry[1] <= now:
            return None
        return entry[0]

    def cache_set(self, key: str, payload: Any, now: datetime, ttl: timedelta) -> None:
        self._cache[key] = (payload, now + ttl)

    def save_run(self, run: RunRecord, spans: list[SpanRecord]) -> None:
        self.runs[run.id] = run
        self.spans[run.id] = list(spans)

    # --- dashboard numbers ---------------------------------------------------

    def usage_totals(self) -> dict[str, Any]:
        runs = list(self.runs.values())
        return {
            "runs": len(runs),
            "ok_runs": sum(r.status == "ok" for r in runs),
            "input_tokens": sum(r.input_tokens for r in runs),
            "cache_read_tokens": sum(r.cache_read_tokens for r in runs),
            "cache_write_tokens": sum(r.cache_write_tokens for r in runs),
            "output_tokens": sum(r.output_tokens for r in runs),
            "cost_usd": float(sum(r.cost_usd for r in runs)),
            "avg_duration_ms": sum(r.duration_ms for r in runs) / len(runs) if runs else 0.0,
        }

    @staticmethod
    def _prompt(r: RunRecord) -> int:
        return r.input_tokens + r.cache_read_tokens + r.cache_write_tokens

    def usage_by_day(self, days: int) -> list[dict[str, Any]]:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        grouped: dict[date, list[RunRecord]] = {}
        for r in self.runs.values():
            if r.created_at >= cutoff:
                grouped.setdefault(r.created_at.astimezone(IST).date(), []).append(r)
        return [
            {"day": day.isoformat(), "runs": len(rs),
             "input_tokens": sum(map(self._prompt, rs)),
             "output_tokens": sum(r.output_tokens for r in rs),
             "cost_usd": float(sum(r.cost_usd for r in rs))}
            for day, rs in sorted(grouped.items())
        ]  # fmt: skip

    def usage_by_model(self) -> list[dict[str, Any]]:
        grouped: dict[str, list[RunRecord]] = {}
        for r in self.runs.values():
            grouped.setdefault(r.model, []).append(r)
        rows = [
            {"model": m, "runs": len(rs), "input_tokens": sum(map(self._prompt, rs)),
             "output_tokens": sum(r.output_tokens for r in rs),
             "cost_usd": float(sum(r.cost_usd for r in rs))}
            for m, rs in grouped.items()
        ]  # fmt: skip
        return sorted(rows, key=lambda row: -row["cost_usd"])

    @staticmethod
    def _run_dict(r: RunRecord) -> dict[str, Any]:
        return {
            "id": r.id, "question": r.question, "status": r.status, "model": r.model,
            "effort": r.effort, "input_tokens": r.input_tokens,
            "cache_read_tokens": r.cache_read_tokens, "cache_write_tokens": r.cache_write_tokens,
            "output_tokens": r.output_tokens, "cost_usd": float(r.cost_usd),
            "duration_ms": r.duration_ms, "created_at": r.created_at.isoformat(),
        }  # fmt: skip

    def recent_runs(self, limit: int) -> list[dict[str, Any]]:
        ordered = sorted(self.runs.values(), key=lambda r: r.created_at, reverse=True)
        return [self._run_dict(r) for r in ordered[:limit]]

    def run_detail(self, run_id: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if run is None:
            return None
        detail = self._run_dict(run)
        detail["answer"] = run.answer
        detail["spans"] = [
            {"kind": s.kind, "name": s.name, "duration_ms": s.duration_ms, "input": s.input,
             "output": s.output, "error": s.error}
            for s in self.spans.get(run_id, [])
        ]  # fmt: skip
        return detail

    def data_overview(self) -> dict[str, Any]:
        times = [a.published_at for a in self._announcements.values()]
        days = sorted({day for _, day in self._prices})
        reports = []
        for index, doc in enumerate(self._documents):
            own = [p for _, i, p in self._passages if i == index]
            reports.append({"symbol": doc.symbol, "fiscal_year": doc.fiscal_year,
                            "title": doc.title, "passages": len(own),
                            "pages": max((p.page for p in own), default=0)})  # fmt: skip
        iso = lambda v: v.isoformat() if v else None  # noqa: E731
        return {
            "companies": len(self._companies),
            "announcements": {"count": len(times), "first": iso(min(times, default=None)),
                              "last": iso(max(times, default=None))},
            "prices": {"days": len(days), "first": iso(days[0] if days else None),
                       "last": iso(days[-1] if days else None)},
            "reports": reports,
        }  # fmt: skip
