# Market Research Agent

A research agent for companies listed on the NSE. It answers questions from public
sources and cites every claim. It does not give investment advice.

**Status:** milestones 1 to 3 of 6 are built (data sources and tools, the agent loop, and
search over annual reports), plus a local dashboard and an MCP server for Claude Desktop.
**Not yet done:** the 50-question evaluation set (milestone 4), so no accuracy figure is claimed.
It runs locally and is not hosted. See `docs/` for the requirements, design and build plan, and
`docs/05-milestone-2-findings.md` for what the first real runs showed.

## Run it locally

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
docker compose up -d            # local PostgreSQL on port 5433
uv sync                         # install dependencies
uv run mra db init              # create tables
uv run mra sync companies       # NSE company list
uv run mra sync announcements   # latest exchange announcements
uv run mra sync prices --days 30
```

Read the annual reports (downloads the five PDFs listed in `corpus/reports.json` into
`data/`, then embeds them with a small local model; the first run also downloads the model):

```bash
uv run mra ingest                 # all five; safe to repeat, a stored file is skipped
uv run mra ingest --symbol INFY   # just one
```

Try a tool and see exactly what the model will see:

```bash
uv run mra tool resolve_company query="hdfc bank"
uv run mra tool get_market_data symbol=RELIANCE period=1mo
uv run mra tool get_announcements symbol=GLENMARK days=7
uv run mra tool get_news symbol=INFY days=7
uv run mra tool search_filings symbol=INFY query="operating margin" fiscal_year=2026
```

## Dashboard

```bash
uv run mra serve        # http://127.0.0.1:8000 (this machine only)
```

Sidebar pages: **Ask** (live steps, cited answer), **Usage & cost** (tokens are exact from each
API response; cost is tokens x list prices, an estimate), **Data** (what is stored, GNews calls
used today), **Connect** (your own API key, or Claude Desktop through `mra mcp`).
Add `GNEWS_API_KEY` to `.env` (free key from gnews.io, 100 requests a day) to use GNews for news.

## Ask a question

Needs model access: run `ant auth login`, or set `ANTHROPIC_API_KEY`. Model calls cost money;
each question has a hard cost limit (`MRA_RUN_BUDGET_USD`, default $0.50).

```bash
uv run mra db init     # adds the run tables if you set up before milestone 2
uv run mra ask "What did Glenmark announce this week?" --trace
```

It prints the answer, the sources it cites, and one line with tokens, cost and time.
Every run and its timed steps are saved to the `runs` and `spans` tables.

## Tests

```bash
uv run pytest
uv run ruff check .
```

Tests use saved responses in `tests/fixtures/` and never touch the network or a database.

## Data sources

| Data | Source |
|---|---|
| Company list, announcements, end-of-day prices | NSE public files and RSS feed |
| News headlines | GNews (with your free key), otherwise the GDELT DOC API |
| Annual reports | Five FY2026 reports listed in `corpus/reports.json` (public filings) |

All requests identify the client honestly and are rate limited. Announcement history
starts on the day the sync job first runs.

## License

MIT. See `LICENSE`.
