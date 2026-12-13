"""The local web server: the dashboard page and the JSON routes behind it.

It listens on 127.0.0.1 only. As a second line of defence it rejects any request whose Host or
Origin is not the local machine, so another website open in your browser cannot make your
browser call this server (which could spend your API key).
"""

from __future__ import annotations

import json
import queue
import shutil
import threading
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anthropic
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mra.agent.budget import Budget
from mra.agent.loop import RunResult, run
from mra.agent.model import AnthropicModel, ModelClient
from mra.config import PROJECT_ROOT, Settings
from mra.db.repo import Repo
from mra.models import SpanRecord
from mra.rag.embed import Embedder
from mra.sources import gnews
from mra.sources.http import Fetcher
from mra.sources.nse import IST
from mra.tools.context import ToolContext
from mra.tracing.recorder import Recorder
from mra.web.keys import InvalidKey, KeyStore

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
CLAUDE_DESKTOP_CONFIG = "~/Library/Application Support/Claude/claude_desktop_config.json"

ModelFactory = Callable[[str | None], ModelClient]


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class KeyBody(BaseModel):
    api_key: str = Field(min_length=1, max_length=500)


def _step_event(span: SpanRecord) -> dict[str, Any]:
    detail: dict[str, Any] | None = None
    if span.kind == "tool":
        detail = span.input
    elif span.kind == "model" and span.output:
        detail = {"stop_reason": span.output.get("stop_reason"), "tools": span.output["tool_calls"]}
    return {
        "type": "step", "kind": span.kind, "name": span.name,
        "duration_ms": span.duration_ms, "error": span.error, "detail": detail,
    }  # fmt: skip


def _done_event(result: RunResult) -> dict[str, Any]:
    r = result.record
    return {
        "type": "done",
        "status": result.status,
        "answer": result.answer,
        "sources": [
            {**asdict(s), "published_at": s.published_at.isoformat() if s.published_at else None}
            for s in result.sources
        ],
        "run": {
            "id": r.id, "model": r.model, "effort": r.effort,
            "input_tokens": r.input_tokens, "cache_read_tokens": r.cache_read_tokens,
            "cache_write_tokens": r.cache_write_tokens, "output_tokens": r.output_tokens,
            "cost_usd": float(r.cost_usd), "duration_ms": r.duration_ms,
        },
    }  # fmt: skip


def create_app(
    settings: Settings,
    repo_factory: Callable[[], Repo],
    *,
    fetcher: Fetcher,
    embedder: Embedder | None = None,
    model_factory: ModelFactory | None = None,
    keys: KeyStore | None = None,
) -> FastAPI:
    keys = keys or KeyStore()
    app = FastAPI(title="Market Research Agent", docs_url=None, redoc_url=None, openapi_url=None)
    one_at_a_time = threading.Lock()  # one question at a time: no accidental double spending

    def make_model(api_key: str | None) -> ModelClient:
        if model_factory:
            return model_factory(api_key)
        client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        return AnthropicModel(client, settings.model, settings.effort)

    @app.middleware("http")
    async def only_local(request: Request, call_next):
        host = urlsplit("//" + (request.headers.get("host") or "")).hostname or ""
        if host not in LOCAL_HOSTS:
            return JSONResponse({"error": "This server only answers local requests."}, 403)
        origin = request.headers.get("origin")
        if origin and (urlsplit(origin).hostname or "") not in LOCAL_HOSTS:
            return JSONResponse({"error": "Requests from other sites are not allowed."}, 403)
        return await call_next(request)

    # --- page ----------------------------------------------------------------

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # --- asking ----------------------------------------------------------------

    @app.post("/api/ask")
    def ask(body: Question) -> StreamingResponse:
        if not one_at_a_time.acquire(blocking=False):
            raise HTTPException(409, "A question is already running. Wait for it to finish.")
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def worker() -> None:
            repo = repo_factory()
            try:
                model = make_model(keys.key_for_client())
                recorder = Recorder(
                    model.model, model.effort, on_span=lambda s: events.put(_step_event(s))
                )
                events.put({"type": "start", "run_id": recorder.run_id})
                ctx = ToolContext(
                    repo=repo, fetcher=fetcher, embedder=embedder,
                    gnews_api_key=settings.gnews_api_key,
                )  # fmt: skip
                result = run(
                    body.question, model=model, ctx=ctx, recorder=recorder,
                    budget=Budget(max_cost_usd=settings.run_budget_usd),
                )  # fmt: skip
                events.put(_done_event(result))
            except TypeError as exc:
                text = "No model credentials found. Open Connect and add an API key."
                events.put({"type": "error", "message": text if "authentication" in str(exc).lower()
                            else "The run failed unexpectedly."})  # fmt: skip
            except Exception as exc:  # noqa: BLE001 - tell the page instead of dropping the stream
                events.put({"type": "error", "message": f"The run failed ({type(exc).__name__})."})
            finally:
                repo.close()
                one_at_a_time.release()
                events.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def stream() -> Iterator[str]:
            while (event := events.get()) is not None:
                yield json.dumps(event) + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    # --- usage -----------------------------------------------------------------

    def with_repo(fn: Callable[[Repo], Any]) -> Any:
        repo = repo_factory()
        try:
            return fn(repo)
        finally:
            repo.close()

    @app.get("/api/usage/summary")
    def usage_summary() -> dict[str, Any]:
        return with_repo(lambda r: {"totals": r.usage_totals(), "by_model": r.usage_by_model()})

    @app.get("/api/usage/daily")
    def usage_daily(days: int = 30) -> list[dict[str, Any]]:
        days = max(1, min(days, 365))
        rows = {d["day"]: d for d in with_repo(lambda r: r.usage_by_day(days))}
        today = datetime.now(IST).date()
        empty = {"runs": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        span = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
        return [rows.get(d.isoformat(), {"day": d.isoformat(), **empty}) for d in span]

    @app.get("/api/usage/runs")
    def usage_runs(limit: int = 50) -> list[dict[str, Any]]:
        return with_repo(lambda r: r.recent_runs(max(1, min(limit, 200))))

    @app.get("/api/usage/runs/{run_id}")
    def usage_run(run_id: str) -> dict[str, Any]:
        detail = with_repo(lambda r: r.run_detail(run_id))
        if detail is None:
            raise HTTPException(404, "No such run.")
        return detail

    # --- data and status ----------------------------------------------------------

    def gnews_status(repo: Repo) -> dict[str, Any]:
        used = repo.api_calls("gnews", datetime.now(UTC).date())
        return {"enabled": bool(settings.gnews_api_key), "calls_today": used,
                "limit": gnews.DAILY_LIMIT}  # fmt: skip

    @app.get("/api/data")
    def data() -> dict[str, Any]:
        def build(repo: Repo) -> dict[str, Any]:
            overview = repo.data_overview()
            overview["news"] = {
                "source": "GNews" if settings.gnews_api_key else "GDELT",
                **gnews_status(repo),
            }
            overview["search_ready"] = embedder is not None
            return overview

        return with_repo(build)

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        def build(repo: Repo) -> dict[str, Any]:
            today = datetime.now(IST).date().isoformat()
            row = next((d for d in repo.usage_by_day(2) if d["day"] == today), None)
            return {
                "connection": keys.status(),
                "model": settings.model,
                "effort": settings.effort,
                "today": {
                    "runs": row["runs"] if row else 0,
                    "cost_usd": row["cost_usd"] if row else 0.0,
                    "input_tokens": row["input_tokens"] if row else 0,
                    "output_tokens": row["output_tokens"] if row else 0,
                },
                "run_budget_usd": settings.run_budget_usd,
            }

        return with_repo(build)

    # --- connection ------------------------------------------------------------------

    @app.get("/api/connection")
    def connection() -> dict[str, Any]:
        return keys.status()

    @app.put("/api/connection")
    def set_connection(body: KeyBody) -> dict[str, Any]:
        try:
            keys.set(body.api_key)
        except InvalidKey as exc:
            raise HTTPException(422, str(exc)) from None
        return keys.status()

    @app.delete("/api/connection")
    def clear_connection() -> dict[str, Any]:
        keys.clear()
        return keys.status()

    @app.post("/api/connection/test")
    def test_connection() -> dict[str, Any]:
        """Check the credential by looking up the model. This sends no prompt and costs nothing."""
        try:
            key = keys.key_for_client()
            client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
            info = client.models.retrieve(settings.model)
            return {
                "ok": True,
                "message": f"Connected. {getattr(info, 'display_name', settings.model)} is ready.",
            }
        except anthropic.AuthenticationError:
            return {"ok": False, "message": "The service rejected this credential."}
        except TypeError:
            return {
                "ok": False,
                "message": "No credential found. Add an API key, or run `ant auth login`.",
            }
        except anthropic.APIConnectionError:
            return {"ok": False, "message": "Could not reach the Anthropic service."}
        except anthropic.APIStatusError as exc:
            return {
                "ok": False,
                "message": f"The service returned an error (HTTP {exc.status_code}).",
            }

    @app.get("/api/connection/desktop")
    def desktop() -> dict[str, Any]:
        uv = shutil.which("uv") or "uv"
        return {
            "config_path": CLAUDE_DESKTOP_CONFIG,
            "snippet": {
                "mcpServers": {
                    "market-research": {
                        "command": uv,
                        "args": ["--directory", str(PROJECT_ROOT), "run", "mra", "mcp"],
                    }
                }
            },
            "tools": [
                "resolve_company",
                "get_announcements",
                "get_news",
                "get_market_data",
                "search_filings",
            ],  # fmt: skip
            "note": (
                "Tokens used inside Claude Desktop are billed to your Claude plan "
                "and are not counted here."
            ),
        }

    return app
