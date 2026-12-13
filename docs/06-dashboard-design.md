# 06 — Dashboard, GNews and connection options (requirements + design)

Status: **approved and built.** Deviations from this design: (1) the connection test calls `models.retrieve`, which sends no prompt and costs nothing (the design said a tiny paid call); (2) usage SQL lives in `db/repo.py` with the rest of the SQL, so there is no `web/stats.py`; (3) the GNews client is built and tested on saved responses, but **not yet run against the live service** because no key was in `.env` at build time.
This replaces milestone 5 in `04-build-plan.md` with a wider scope and adds a news source change.

## 1. What you asked for

1. A web dashboard in this project: sidebar, header, main section.
2. Token use and cost shown, and they must be real.
3. It must run on your own machine.
4. News from GNews (you add the key; free plan, 100 requests per day).
5. Two ways to connect: a user's own Anthropic API key, or Claude Desktop.

## 2. Decisions that need your yes

| # | Decision | My choice | Why |
|---|---|---|---|
| D1 | What "connect to Claude Desktop" means | An **MCP server** (`mra mcp`). Claude Desktop launches it and can then call our five tools (company lookup, announcements, news, prices, annual-report search) using the user's own Claude plan. | It is the only supported way to plug a tool set into Claude Desktop. The model then runs inside Claude Desktop, so **our dashboard cannot count those tokens** (Desktop bills them to the user's plan). The dashboard says so instead of showing a made-up number. If you meant something else (for example signing in with a Claude account), tell me. |
| D2 | News source | GNews replaces GDELT as the main source. GDELT stays as a fallback only if the GNews key is missing. | GDELT has been rate-limiting this machine. GNews is a proper API with a key. |
| D3 | Frontend | One HTML page, plain CSS and JavaScript, no build step and no framework. | The code stays small enough to read and explain in full. A framework adds hundreds of files that cannot be read in full. |
| D4 | Server | FastAPI, serving the page and a small JSON/event-stream API, **bound to 127.0.0.1 only**. | Nothing outside your machine can reach it. |
| D5 | Pricing honesty | Tokens are exact (read from each API response). Cost is **tokens × the published price table** in `tracing/pricing.py`, labelled "estimated from list prices". | The API does not return a dollar amount. Calling a calculation "real billing" would be false. Your Anthropic console is the source of truth for the bill. |

## 3. Requirements

**Functional**
- F1 Ask page: type a question, watch steps appear as they happen (model call, tool call, citation check), then the answer with clickable sources.
- F2 Usage page: from the stored runs only. Totals (runs, tokens in, tokens from cache, tokens out, estimated cost), a per-day bar chart, a table of recent runs with tokens, cost and time per run, and a per-model split.
- F3 Data page: what the system actually holds — companies synced, announcements (and the date they start), price days, annual reports loaded (company, year, passages), and GNews calls used today out of 100.
- F4 Connect page: choose how the model is reached (see section 5) and test the connection.
- F5 Header: connection status, model, effort, today's estimated spend.
- F6 Sidebar: Ask, Usage, Data, Connect.

**Non-functional**
- N1 Runs only on localhost. No login, because nothing is exposed.
- N2 A user's API key is never written to the database, a log or a trace, and never returned by any API route.
- N3 GNews: never exceed 100 calls per day; cache each answer for 6 hours; when the limit is reached say so, do not fail silently.
- N4 Every number on the Usage page comes from a database row. Empty state says "no runs yet", not zeros that look real.
- N5 Existing tests keep passing; new code has tests (fake model, saved GNews response, no network).

**Out of scope now**: user accounts, hosting on a public server (milestone 6), streaming individual answer tokens (steps stream; the answer arrives whole), any investment advice feature.

## 4. High-level design

```mermaid
flowchart LR
    B[Browser: one page] -- HTTP + event stream --> S[FastAPI on 127.0.0.1]
    S --> A[Agent loop - existing]
    A --> M[Anthropic API]
    A --> T[Tools - existing + GNews]
    T --> DB[(PostgreSQL + pgvector)]
    S --> DB
    CD[Claude Desktop] -- MCP over stdio --> MCP[mra mcp server]
    MCP --> T
```

The agent loop, tools, tracing and database already exist. New parts: the web server, the page, GNews, the MCP server, and a callback in the loop that reports each step as it finishes.

## 5. Connection options

**Option A — your own Anthropic API key.** Three ways, first match wins: the key typed on the Connect page (kept in the server's memory only, lost on restart), `ANTHROPIC_API_KEY` in `.env`, or an `ant auth login` sign-in. The page shows only *which* is active ("key ending …a1b2"), never the key. The Test button looks up the model, which sends no prompt and costs nothing.

**Option B — Claude Desktop (MCP).** `mra mcp` runs a tool server over stdio. The Connect page shows the exact JSON to paste into Claude Desktop's config file (path for macOS) and a check that the server starts. Nothing is written to Claude Desktop's config for you. Only the five read-only tools are exposed; no tool can write to the database or the file system.

## 6. Low-level design

**New files**
```
src/mra/web/app.py        FastAPI app, routes below, binds 127.0.0.1
src/mra/web/static/index.html, app.css, app.js     the page (hash-routed: #ask #usage #data #connect)
src/mra/web/stats.py      SQL for usage totals / per day / per model / recent runs
src/mra/web/keys.py       holds the typed key in memory; reports only its last 4 characters
src/mra/sources/gnews.py  GNews client + parser (+ daily call counter)
src/mra/mcp_server.py     MCP server exposing the five tools
```
**Changed:** `agent/loop.py` gets an optional `on_step(span)` callback; `tools/news.py` uses GNews; `db/schema.sql` adds `api_usage(day, provider, calls)`; `cli.py` adds `mra serve` and `mra mcp`; `config.py` reads `GNEWS_API_KEY`.

**Routes**
| Route | Does |
|---|---|
| `GET /` | the page |
| `POST /api/ask` `{question}` → event stream | runs the agent; sends one event per step, then the final answer, sources and the run's tokens and cost |
| `GET /api/usage/summary`, `/api/usage/daily?days=30`, `/api/usage/runs?limit=50` | Usage page data, straight from `runs` |
| `GET /api/data` | counts for the Data page, including GNews calls today |
| `GET /api/connection`, `PUT /api/connection` `{api_key}`, `DELETE /api/connection`, `POST /api/connection/test` | Option A; responses never contain the key |
| `GET /api/connection/desktop` | the config snippet for Option B |

**GNews details.** `GET https://gnews.io/api/v4/search?q="<company name>"&lang=en&country=in&max=10&apikey=…`. The key travels only in that request to GNews and is never stored in a trace (span inputs record the query, not the URL with the key). The counter row `api_usage('gnews', today)` is incremented before each call; at 100 the tool returns "daily news limit reached, resets at midnight UTC" as a citable record. Free-plan articles are, I believe, delayed by about 12 hours and the plan is meant for development use; I will confirm both against GNews's current terms before relying on them, and the Data page will state the delay.

**Security checks that get tests:** key never in any response body or log line; server refuses to bind to anything but loopback; MCP exposes exactly five named tools; requests with a browser `Origin` that is not localhost are rejected (stops other websites you visit from calling your local server and spending your key).

## 7. Build order (each step runs and is checked before the next)

1. GNews source, counter, tool switch, tests, then one live call with your key.
2. Loop `on_step` callback, `mra serve`, `/api/ask`, `/api/usage/*`, `/api/data`; tests with a fake model.
3. The page: shell (sidebar, header, main) and the Usage page first, then Ask, Data, Connect.
4. MCP server and the Connect page's Desktop section; tested by starting it and listing its tools.
5. Run it on your machine, ask real questions in the browser, compare the Usage page against the stored rows, screenshot-check each page.

## 8. Risks I can already see
- GNews free plan: 100 calls a day is about 100 news lookups at best; delayed articles mean "news this morning" questions may miss items.
- Claude Desktop tool calls are not counted by us (D1). Anyone reading the dashboard must not assume they are.
- Ten-point model cost: Opus 5.5 runs cost about $0.02–0.05 each at medium effort; the $0.50 per-run cap stays.
