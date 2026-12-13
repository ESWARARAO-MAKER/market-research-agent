"""Storage interface and its PostgreSQL implementation.

All SQL in the project lives in this file. Everything else talks to the `Repo`
interface, so tests can use the in-memory version in `memory.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from importlib import resources
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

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


class Repo(Protocol):
    def init_schema(self) -> None: ...
    def close(self) -> None: ...

    def upsert_companies(self, companies: list[Company]) -> int: ...
    def all_companies(self) -> list[Company]: ...
    def get_company(self, symbol: str) -> Company | None: ...

    def add_announcements(self, items: list[Announcement]) -> int:
        """Store announcements not seen before. Returns how many were new."""
        ...

    def list_announcements(
        self, symbol: str, since: datetime, limit: int
    ) -> list[Announcement]: ...

    def announcements_start(self) -> datetime | None:
        """When the oldest stored announcement was published, or None if there are none."""
        ...

    def upsert_prices(self, prices: list[DailyPrice]) -> int: ...
    def price_history(self, symbol: str, since: date) -> list[DailyPrice]:
        """Prices on or after `since`, oldest first."""
        ...

    def price_days(self) -> set[date]:
        """Every day for which prices are stored."""
        ...

    def api_calls(self, provider: str, day: date) -> int:
        """How many calls were made to a rate-limited provider on this day."""
        ...

    def count_api_call(self, provider: str, day: date) -> None: ...

    def has_document(self, sha256: str) -> bool: ...
    def add_document(self, doc: Document, passages: list[NewPassage]) -> int:
        """Store a document and its passages together. Returns the passage count."""
        ...

    def list_documents(self) -> list[Document]: ...

    def search_by_vector(
        self, symbol: str, embedding: list[float], fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        """The passages whose meaning is closest to the embedding, closest first."""
        ...

    def search_by_text(
        self, symbol: str, query: str, fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        """The passages containing the query's words, best match first."""
        ...

    def cache_get(self, key: str, now: datetime) -> Any | None: ...
    def cache_set(self, key: str, payload: Any, now: datetime, ttl: timedelta) -> None: ...

    def save_run(self, run: RunRecord, spans: list[SpanRecord]) -> None:
        """Store a finished run and its spans together."""
        ...

    # Numbers for the dashboard. Every figure is read from stored runs, never estimated here.
    def usage_totals(self) -> dict[str, Any]: ...
    def usage_by_day(self, days: int) -> list[dict[str, Any]]:
        """One row per day (India time) that has runs, oldest first."""
        ...

    def usage_by_model(self) -> list[dict[str, Any]]: ...
    def recent_runs(self, limit: int) -> list[dict[str, Any]]: ...
    def run_detail(self, run_id: str) -> dict[str, Any] | None: ...
    def data_overview(self) -> dict[str, Any]: ...


_RUN_COLUMNS = (
    "id::text, question, status, model, effort, input_tokens, cache_read_tokens,"
    " cache_write_tokens, output_tokens, cost_usd, duration_ms, created_at"
)


def _run_row(r: tuple) -> dict[str, Any]:
    return {
        "id": r[0], "question": r[1], "status": r[2], "model": r[3], "effort": r[4],
        "input_tokens": r[5], "cache_read_tokens": r[6], "cache_write_tokens": r[7],
        "output_tokens": r[8], "cost_usd": float(r[9]), "duration_ms": r[10],
        "created_at": r[11].isoformat(),
    }  # fmt: skip


def _vector_literal(embedding: list[float]) -> str:
    """pgvector reads a vector written as text, e.g. '[0.1,0.2]'."""
    return "[" + ",".join(f"{x:.7g}" for x in embedding) + "]"


class PostgresRepo:
    def __init__(self, database_url: str) -> None:
        self._conn = psycopg.connect(database_url, autocommit=True)

    def close(self) -> None:
        self._conn.close()

    def init_schema(self) -> None:
        sql = resources.files("mra.db").joinpath("schema.sql").read_text(encoding="utf-8")
        self._conn.execute(sql)

    # --- companies ---------------------------------------------------------

    def upsert_companies(self, companies: list[Company]) -> int:
        with self._conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO companies (symbol, name, isin) VALUES (%s, %s, %s)
                ON CONFLICT (symbol) DO UPDATE
                SET name = EXCLUDED.name, isin = EXCLUDED.isin, updated_at = now()
                """,
                [(c.symbol, c.name, c.isin) for c in companies],
            )
        return len(companies)

    def all_companies(self) -> list[Company]:
        rows = self._conn.execute("SELECT symbol, name, isin FROM companies").fetchall()
        return [Company(*row) for row in rows]

    def get_company(self, symbol: str) -> Company | None:
        row = self._conn.execute(
            "SELECT symbol, name, isin FROM companies WHERE symbol = %s", (symbol,)
        ).fetchone()
        return Company(*row) if row else None

    # --- announcements -----------------------------------------------------

    def add_announcements(self, items: list[Announcement]) -> int:
        if not items:
            return 0
        with self._conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO announcements
                    (url, company_name, symbol, subject, description, published_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (url) DO NOTHING
                """,
                [
                    (a.url, a.company_name, a.symbol, a.subject, a.description, a.published_at)
                    for a in items
                ],
            )
            return cur.rowcount

    def list_announcements(self, symbol: str, since: datetime, limit: int) -> list[Announcement]:
        rows = self._conn.execute(
            """
            SELECT company_name, symbol, subject, description, url, published_at
            FROM announcements
            WHERE symbol = %s AND published_at >= %s
            ORDER BY published_at DESC
            LIMIT %s
            """,
            (symbol, since, limit),
        ).fetchall()
        return [Announcement(*row) for row in rows]

    def announcements_start(self) -> datetime | None:
        row = self._conn.execute("SELECT MIN(published_at) FROM announcements").fetchone()
        return row[0] if row else None

    # --- prices ------------------------------------------------------------

    def upsert_prices(self, prices: list[DailyPrice]) -> int:
        if not prices:
            return 0
        with self._conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO daily_prices
                    (symbol, day, prev_close, open, high, low, close, volume, delivery_pct)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (symbol, day) DO UPDATE SET
                    prev_close = EXCLUDED.prev_close, open = EXCLUDED.open,
                    high = EXCLUDED.high, low = EXCLUDED.low, close = EXCLUDED.close,
                    volume = EXCLUDED.volume, delivery_pct = EXCLUDED.delivery_pct
                """,
                [
                    (
                        p.symbol,
                        p.day,
                        p.prev_close,
                        p.open,
                        p.high,
                        p.low,
                        p.close,
                        p.volume,
                        p.delivery_pct,
                    )
                    for p in prices
                ],
            )
        return len(prices)

    def price_history(self, symbol: str, since: date) -> list[DailyPrice]:
        rows = self._conn.execute(
            """
            SELECT symbol, day, prev_close, open, high, low, close, volume, delivery_pct
            FROM daily_prices
            WHERE symbol = %s AND day >= %s
            ORDER BY day
            """,
            (symbol, since),
        ).fetchall()
        return [DailyPrice(*row) for row in rows]

    def price_days(self) -> set[date]:
        rows = self._conn.execute("SELECT DISTINCT day FROM daily_prices").fetchall()
        return {row[0] for row in rows}

    # --- rate-limited providers ----------------------------------------------

    def api_calls(self, provider: str, day: date) -> int:
        row = self._conn.execute(
            "SELECT calls FROM api_usage WHERE provider = %s AND day = %s", (provider, day)
        ).fetchone()
        return row[0] if row else 0

    def count_api_call(self, provider: str, day: date) -> None:
        self._conn.execute(
            """
            INSERT INTO api_usage (provider, day, calls) VALUES (%s, %s, 1)
            ON CONFLICT (provider, day) DO UPDATE SET calls = api_usage.calls + 1
            """,
            (provider, day),
        )

    # --- reports -----------------------------------------------------------

    def has_document(self, sha256: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM documents WHERE sha256 = %s", (sha256,)).fetchone()
        return row is not None

    def add_document(self, doc: Document, passages: list[NewPassage]) -> int:
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO documents (symbol, doc_type, fiscal_year, title, url, sha256)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (doc.symbol, doc.doc_type, doc.fiscal_year, doc.title, doc.url, doc.sha256),
            )
            document_id = cur.fetchone()[0]
            cur.executemany(
                "INSERT INTO passages (document_id, page, text, embedding)"
                " VALUES (%s, %s, %s, %s::vector)",
                [(document_id, p.page, p.text, _vector_literal(p.embedding)) for p in passages],
            )
        return len(passages)

    def list_documents(self) -> list[Document]:
        rows = self._conn.execute(
            "SELECT symbol, doc_type, fiscal_year, title, url, sha256 FROM documents"
            " ORDER BY symbol, fiscal_year"
        ).fetchall()
        return [Document(*row) for row in rows]

    _HIT_COLUMNS = "p.id, d.symbol, d.fiscal_year, d.title, d.url, p.page, p.text"

    def search_by_vector(
        self, symbol: str, embedding: list[float], fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        rows = self._conn.execute(
            f"""
            SELECT {self._HIT_COLUMNS}
            FROM passages p JOIN documents d ON d.id = p.document_id
            WHERE d.symbol = %s AND (%s::int IS NULL OR d.fiscal_year = %s)
            ORDER BY p.embedding <=> %s::vector
            LIMIT %s
            """,
            (symbol, fiscal_year, fiscal_year, _vector_literal(embedding), limit),
        ).fetchall()
        return [PassageHit(*row) for row in rows]

    def search_by_text(
        self, symbol: str, query: str, fiscal_year: int | None, limit: int
    ) -> list[PassageHit]:
        terms = query_terms(query)
        if not terms:
            return []
        # Any word may match; passages matching more words rank higher.
        tsquery = " | ".join(terms)
        rows = self._conn.execute(
            f"""
            SELECT {self._HIT_COLUMNS}
            FROM passages p JOIN documents d ON d.id = p.document_id
            WHERE d.symbol = %s AND (%s::int IS NULL OR d.fiscal_year = %s)
              AND p.tsv @@ to_tsquery('english', %s)
            ORDER BY ts_rank_cd(p.tsv, to_tsquery('english', %s)) DESC, p.id
            LIMIT %s
            """,
            (symbol, fiscal_year, fiscal_year, tsquery, tsquery, limit),
        ).fetchall()
        return [PassageHit(*row) for row in rows]

    # --- cache -------------------------------------------------------------

    def cache_get(self, key: str, now: datetime) -> Any | None:
        row = self._conn.execute(
            "SELECT payload FROM fetch_cache WHERE cache_key = %s AND expires_at > %s",
            (key, now),
        ).fetchone()
        return row[0] if row else None

    def cache_set(self, key: str, payload: Any, now: datetime, ttl: timedelta) -> None:
        self._conn.execute(
            """
            INSERT INTO fetch_cache (cache_key, payload, expires_at) VALUES (%s, %s, %s)
            ON CONFLICT (cache_key) DO UPDATE
            SET payload = EXCLUDED.payload, expires_at = EXCLUDED.expires_at
            """,
            (key, Jsonb(payload), now + ttl),
        )

    # --- dashboard numbers -----------------------------------------------------

    def usage_totals(self) -> dict[str, Any]:
        row = self._conn.execute(
            """
            SELECT COUNT(*), COUNT(*) FILTER (WHERE status = 'ok'),
                   COALESCE(SUM(input_tokens), 0), COALESCE(SUM(cache_read_tokens), 0),
                   COALESCE(SUM(cache_write_tokens), 0), COALESCE(SUM(output_tokens), 0),
                   COALESCE(SUM(cost_usd), 0), COALESCE(AVG(duration_ms), 0)
            FROM runs
            """
        ).fetchone()
        keys = ("runs", "ok_runs", "input_tokens", "cache_read_tokens", "cache_write_tokens",
                "output_tokens", "cost_usd", "avg_duration_ms")  # fmt: skip
        values = [float(v) if k in ("cost_usd", "avg_duration_ms") else int(v)
                  for k, v in zip(keys, row, strict=True)]  # fmt: skip
        return dict(zip(keys, values, strict=True))

    def usage_by_day(self, days: int) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT (created_at AT TIME ZONE 'Asia/Kolkata')::date AS day, COUNT(*),
                   SUM(input_tokens + cache_read_tokens + cache_write_tokens),
                   SUM(output_tokens), SUM(cost_usd)
            FROM runs
            WHERE created_at >= now() - make_interval(days => %s)
            GROUP BY 1 ORDER BY 1
            """,
            (days,),
        ).fetchall()
        return [
            {"day": r[0].isoformat(), "runs": r[1], "input_tokens": int(r[2]),
             "output_tokens": int(r[3]), "cost_usd": float(r[4])}
            for r in rows
        ]  # fmt: skip

    def usage_by_model(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT model, COUNT(*), SUM(input_tokens + cache_read_tokens + cache_write_tokens),
                   SUM(output_tokens), SUM(cost_usd)
            FROM runs GROUP BY model ORDER BY SUM(cost_usd) DESC
            """
        ).fetchall()
        return [
            {"model": r[0], "runs": r[1], "input_tokens": int(r[2]),
             "output_tokens": int(r[3]), "cost_usd": float(r[4])}
            for r in rows
        ]  # fmt: skip

    def recent_runs(self, limit: int) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM runs ORDER BY created_at DESC LIMIT %s", (limit,)
        ).fetchall()
        return [_run_row(r) for r in rows]

    def run_detail(self, run_id: str) -> dict[str, Any] | None:
        try:
            key = uuid.UUID(run_id)
        except ValueError:
            return None
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS}, answer FROM runs WHERE id = %s", (key,)
        ).fetchone()
        if row is None:
            return None
        spans = self._conn.execute(
            "SELECT kind, name, duration_ms, input, output, error FROM spans"
            " WHERE run_id = %s ORDER BY started_at, id",
            (key,),
        ).fetchall()
        detail = _run_row(row[:-1])
        detail["answer"] = row[-1]
        detail["spans"] = [
            {"kind": s[0], "name": s[1], "duration_ms": s[2], "input": s[3], "output": s[4],
             "error": s[5]}
            for s in spans
        ]  # fmt: skip
        return detail

    def data_overview(self) -> dict[str, Any]:
        one = lambda sql: self._conn.execute(sql).fetchone()  # noqa: E731
        companies = one("SELECT COUNT(*) FROM companies")[0]
        ann = one("SELECT COUNT(*), MIN(published_at), MAX(published_at) FROM announcements")
        px = one("SELECT COUNT(DISTINCT day), MIN(day), MAX(day) FROM daily_prices")
        reports = self._conn.execute(
            """
            SELECT d.symbol, d.fiscal_year, d.title, COUNT(p.id), COALESCE(MAX(p.page), 0)
            FROM documents d LEFT JOIN passages p ON p.document_id = d.id
            GROUP BY d.id ORDER BY d.symbol, d.fiscal_year
            """
        ).fetchall()
        iso = lambda v: v.isoformat() if v else None  # noqa: E731
        return {
            "companies": companies,
            "announcements": {"count": ann[0], "first": iso(ann[1]), "last": iso(ann[2])},
            "prices": {"days": px[0], "first": iso(px[1]), "last": iso(px[2])},
            "reports": [
                {
                    "symbol": r[0],
                    "fiscal_year": r[1],
                    "title": r[2],
                    "passages": r[3],
                    "pages": r[4],
                }
                for r in reports
            ],
        }

    # --- runs ----------------------------------------------------------------

    def save_run(self, run: RunRecord, spans: list[SpanRecord]) -> None:
        run_id = uuid.UUID(run.id)
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO runs
                    (id, question, answer, status, model, effort, input_tokens,
                     cache_read_tokens, cache_write_tokens, output_tokens, cost_usd,
                     duration_ms, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    run.question,
                    run.answer,
                    run.status,
                    run.model,
                    run.effort,
                    run.input_tokens,
                    run.cache_read_tokens,
                    run.cache_write_tokens,
                    run.output_tokens,
                    run.cost_usd,
                    run.duration_ms,
                    run.created_at,
                ),
            )
            cur.executemany(
                """
                INSERT INTO spans
                    (run_id, kind, name, started_at, duration_ms, input, output, error)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        run_id,
                        s.kind,
                        s.name,
                        s.started_at,
                        s.duration_ms,
                        Jsonb(s.input) if s.input is not None else None,
                        Jsonb(s.output) if s.output is not None else None,
                        s.error,
                    )
                    for s in spans
                ],
            )
