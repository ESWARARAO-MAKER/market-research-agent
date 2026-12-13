"""Command line entry point.

mra db init
mra sync companies
mra sync announcements
mra sync prices --days 30
mra tool resolve_company query="hdfc bank"
mra tool get_market_data symbol=TCS period=1mo
mra ingest
mra serve                  # the dashboard at http://127.0.0.1:8000
mra mcp                    # tool server for Claude Desktop
mra tool search_filings symbol=INFY query="operating margin" fiscal_year=2026
mra ask "What did Glenmark announce this week?"
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import anthropic

from mra import sync
from mra.agent.budget import Budget
from mra.agent.loop import RunResult, run
from mra.agent.model import AnthropicModel
from mra.config import EFFORT_LEVELS, PROJECT_ROOT, get_settings, load_env_file
from mra.db.repo import PostgresRepo
from mra.rag.embed import FastEmbedder
from mra.rag.ingest import ingest_pdf
from mra.sources.http import Fetcher, SourceError
from mra.sources.news import GDELT_HOST, GDELT_MIN_INTERVAL
from mra.sources.nse import IST
from mra.tools.context import ToolContext
from mra.tools.registry import TOOL_DEFINITIONS, run_tool
from mra.tracing.recorder import Recorder


def _parse_tool_args(pairs: list[str], schema: dict[str, Any]) -> dict[str, Any]:
    """Turn key=value pairs into tool input, converting integers named in the schema."""
    properties = schema["properties"]
    result: dict[str, Any] = {}
    for pair in pairs:
        key, separator, value = pair.partition("=")
        if not separator or key not in properties:
            raise SystemExit(f"Expected key=value with key in {sorted(properties)}; got '{pair}'")
        kinds = properties[key].get("type")
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if value.lower() == "null" and "null" in kinds:
            result[key] = None
        elif "integer" in kinds:
            result[key] = int(value)
        else:
            result[key] = value
    return result


def _context(repo: PostgresRepo, fetcher: Fetcher, gnews_api_key: str | None = None) -> ToolContext:
    # The embedding model is loaded only when a search actually needs it.
    embedder = FastEmbedder(cache_dir=PROJECT_ROOT / "data" / "models")
    return ToolContext(repo=repo, fetcher=fetcher, embedder=embedder, gnews_api_key=gnews_api_key)


def serve_dashboard(settings: Any, fetcher: Fetcher, host: str, port: int) -> int:
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "Refusing to listen on a non-local address: the dashboard has no login.",
            file=sys.stderr,
        )
        return 2
    import uvicorn

    from mra.web.app import create_app

    app = create_app(
        settings,
        lambda: PostgresRepo(settings.database_url),
        fetcher=fetcher,
        embedder=FastEmbedder(cache_dir=PROJECT_ROOT / "data" / "models"),
    )
    print(f"Dashboard: http://{host}:{port}   (Ctrl+C to stop)")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


def ingest_reports(repo: PostgresRepo, fetcher: Fetcher, only: str | None) -> int:
    """Download (if missing) and read every report listed in corpus/reports.json."""
    entries = json.loads((PROJECT_ROOT / "corpus" / "reports.json").read_text(encoding="utf-8"))
    entries = [e for e in entries if only is None or e["symbol"] == only.upper()]
    if not entries:
        print(f"No report is listed for {only}.", file=sys.stderr)
        return 1
    embedder = FastEmbedder(cache_dir=PROJECT_ROOT / "data" / "models")
    folder = PROJECT_ROOT / "data" / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        path: Path = folder / entry["file"]
        if not path.exists():
            print(f"{entry['symbol']}: downloading {entry['url']}")
            path.write_bytes(fetcher.get_bytes(entry["url"], timeout=180.0))
        done = {"last": -1}

        def show(now: int, total: int, symbol: str = entry["symbol"], seen: dict = done) -> None:
            if now // 500 != seen["last"] // 500 or now == total:
                print(f"{symbol}: embedded {now:,} of {total:,} passages")
                seen["last"] = now

        result = ingest_pdf(
            repo,
            embedder,
            path,
            symbol=entry["symbol"],
            fiscal_year=entry["fiscal_year"],
            title=entry["title"],
            url=entry["url"],
            progress=show,
        )
        if result.skipped:
            print(f"{entry['symbol']}: already stored, skipped")
        else:
            print(
                f"{entry['symbol']}: {result.pages} pages, {result.passages:,} passages, "
                f"{result.empty_pages} pages without text, {result.seconds:.0f}s"
            )
    return 0


def format_result(result: RunResult, *, show_trace: bool = False) -> str:
    """The answer, its sources, and one line about what the run cost."""
    lines = [result.answer]
    if result.sources:
        lines += ["", "Sources:"]
        for s in result.sources:
            date = f", {s.published_at}" if s.published_at else ""
            link = f"\n       {s.url}" if s.url else ""
            lines.append(f"  [{s.id}] {s.title} ({s.publisher}{date}){link}")
    if show_trace:
        lines += ["", "Steps:"]
        for span in result.spans:
            detail = f"  ERROR {span.error}" if span.error else ""
            lines.append(f"  {span.kind:<6} {span.name:<20} {span.duration_ms:>6} ms{detail}")
    r = result.record
    model_calls = sum(1 for s in result.spans if s.kind == "model")
    tool_calls = sum(1 for s in result.spans if s.kind == "tool")
    prompt = r.input_tokens + r.cache_read_tokens + r.cache_write_tokens
    lines += [
        "",
        f"run {r.id[:8]} | {result.status} | {model_calls} model call(s), {tool_calls} tool call(s)"
        f" | {prompt:,} tokens in ({r.cache_read_tokens:,} from cache), {r.output_tokens:,} out"
        f" | ${r.cost_usd:.4f} | {r.duration_ms / 1000:.1f}s | {r.model}, effort {r.effort}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mra", description="Market Research Agent")
    commands = parser.add_subparsers(dest="command", required=True)

    db = commands.add_parser("db", help="database setup")
    db.add_argument("action", choices=["init"])

    sync_cmd = commands.add_parser("sync", help="copy public data into the database")
    sync_cmd.add_argument("what", choices=["companies", "announcements", "prices"])
    sync_cmd.add_argument("--days", type=int, default=30, help="for prices: days to look back")

    tool = commands.add_parser("tool", help="run one tool and print what the model would see")
    tool.add_argument("name", choices=[d["name"] for d in TOOL_DEFINITIONS])
    tool.add_argument("args", nargs="*", metavar="key=value")

    ingest = commands.add_parser("ingest", help="read the annual reports in corpus/reports.json")
    ingest.add_argument("--symbol", help="only this company")

    serve = commands.add_parser("serve", help="run the dashboard on this machine")
    serve.add_argument("--host", default="127.0.0.1", help="loopback addresses only")
    serve.add_argument("--port", type=int, default=8000)

    commands.add_parser("mcp", help="tool server for Claude Desktop (talks over stdin/stdout)")

    ask = commands.add_parser("ask", help="ask the agent a question")
    ask.add_argument("question")
    ask.add_argument("--model", help="override MRA_MODEL")
    ask.add_argument("--effort", choices=EFFORT_LEVELS, help="override MRA_EFFORT")
    ask.add_argument("--trace", action="store_true", help="also print the timed steps")

    args = parser.parse_args(argv)
    load_env_file()
    settings = get_settings()
    repo = PostgresRepo(settings.database_url)
    fetcher = Fetcher(settings.user_agent, host_intervals={GDELT_HOST: GDELT_MIN_INTERVAL})

    try:
        if args.command == "db":
            repo.init_schema()
            print("Database tables are ready.")
        elif args.command == "sync":
            if args.what == "companies":
                print(f"Stored {sync.sync_companies(repo, fetcher)} companies.")
            elif args.what == "announcements":
                total, new = sync.sync_announcements(repo, fetcher)
                print(f"Feed had {total} announcements; {new} were new.")
            else:
                today = datetime.now(IST).date()
                loaded = sync.sync_prices(repo, fetcher, today, args.days)
                print(f"Loaded prices for {len(loaded)} day(s): {', '.join(map(str, loaded))}")
        elif args.command == "serve":
            return serve_dashboard(settings, fetcher, args.host, args.port)
        elif args.command == "mcp":
            from mra.mcp_server import serve_mcp

            serve_mcp(_context(repo, fetcher, settings.gnews_api_key))
        elif args.command == "ingest":
            return ingest_reports(repo, fetcher, args.symbol)
        elif args.command == "ask":
            model_name = args.model or settings.model
            effort = args.effort or settings.effort
            result = run(
                args.question,
                model=AnthropicModel(anthropic.Anthropic(), model_name, effort),
                ctx=_context(repo, fetcher, settings.gnews_api_key),
                recorder=Recorder(model_name, effort),
                budget=Budget(max_cost_usd=settings.run_budget_usd),
            )
            print(format_result(result, show_trace=args.trace))
            return 0 if result.status == "ok" else 1
        else:
            definition = next(d for d in TOOL_DEFINITIONS if d["name"] == args.name)
            tool_input = _parse_tool_args(args.args, definition["input_schema"])
            result = run_tool(
                _context(repo, fetcher, settings.gnews_api_key), args.name, tool_input
            )
            text, _ = result.render()
            print(text)
            return 1 if result.is_error else 0
    except SourceError as exc:
        print(f"Could not read the data source: {exc}", file=sys.stderr)
        return 1
    except TypeError as exc:
        if "authentication" in str(exc).lower():
            print(
                "No model credentials found. Run `ant auth login`, or set ANTHROPIC_API_KEY.",
                file=sys.stderr,
            )
            return 2
        raise
    except anthropic.AuthenticationError:
        print("The model service rejected the credentials.", file=sys.stderr)
        return 2
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
