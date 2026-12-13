# 04 — Build Plan

The project is built in six milestones. Each one ends with something that runs and a clear test for "done". The order puts evaluation before the web page on purpose: the scores guide every later change.

Planned time: about three weeks at two to three hours a day, alongside other work. If a milestone runs over, cut scope from the "can be cut" column, not from testing or evaluation.

## Milestones

| # | Milestone | What is built | Done when | Can be cut |
|---|---|---|---|---|
| 0 | Design | These four documents | Reviewed and agreed | — |
| 1 | Sources and tools (**built**) | Project setup, database schema, source clients, sync jobs, four tools (company, announcements, news, market data), tests on saved responses | `pytest` passes; each tool returns real data from the command line. Status: 37 tests pass; three tools verified on real data; the news tool is verified on saved responses only, because the news API was rate limiting during testing | — |
| 2 | Agent (**built and run against the real model**) | System prompt, agent loop, citation checking, budget, tracing to the database, `mra ask` command, loop tests with a fake model | `mra ask "What did Glenmark announce this week?"` prints a cited answer and a cost line. Status: 75 tests pass; 8 real questions were run (about $0.23 in total; 6 to 31 seconds each, except the first at 56 seconds, which led to a fix); see `docs/05-milestone-2-findings.md` | OpenTelemetry export (database spans only) |
| 3 | Filings search (**built; 5 reports loaded; retrieval quality not yet measured**) | PDF ingestion for 5 companies first, embeddings, hybrid search, `search_filings` tool | A filings question is answered with correct page numbers | Remaining 10 companies (add later) |
| 4 | Evaluation | 50-question set, graders, runner, first report; hand check of the grader | A report with real numbers for correctness, citation precision, behaviour, cost and time | `multi_source` category |
| 5 | API and web page | FastAPI routes, event stream, the one-page interface with sources and step timeline, rate limits, spend cap | A question asked in the browser streams an answer with clickable sources | Step timeline (show a simple list) |
| 6 | Ship | Dockerfile, Compose, GitHub Actions (lint, tests, small evaluation, deploy), EC2 with Nginx and HTTPS, README with results | A public link works and CI is green | Automatic deploy (deploy by hand) |

After milestone 6, one improvement cycle is run and written up: pick the weakest evaluation category, change one thing (retrieval mode, passage size, prompt, effort level or a specialist agent), and record the before and after scores. This write-up is the most valuable part of the README.

## Working rules

1. **Understand before moving on.** At the end of each milestone, the author reads every file added and explains it back in their own words. Code that cannot be explained is rewritten until it can.
2. **Small commits with clear messages**, so the history shows the project growing step by step.
3. **Nothing from company repositories.** No code, prompts, schemas or data from any employer or client.
4. **Honest numbers.** The README reports what was measured, including failures.
5. **No secrets in the repository.** Keys stay in environment variables; `.env` is ignored by git.

## What the author should be able to explain

These are the questions this project is designed to answer. Each needs a two-minute answer with an example from the code.

**Agent loop**

- What happens, step by step, between the user's question and the final answer?
- Why must the whole assistant response be sent back, not only the text?
- How are several tool calls in one response handled, and why do all results go back in one message?
- What are stop reasons, and what does the loop do for each?
- How does the loop stop a run that is going on too long?

**Design choices**

- Why one agent and not several? What would make you add a second?
- Why write the loop yourself and not use LangGraph or a hosted agent service?
- Why PostgreSQL with pgvector and not a dedicated vector database?

**Retrieval**

- How is a PDF turned into searchable passages? Why that passage size?
- What is the difference between vector search and keyword search, and why combine them?
- How does reciprocal rank fusion work?
- What went wrong with tables in PDFs, and what did you do about it?

**Evaluation**

- How do you know the agent's answers are correct?
- How does a model-based grader work, and how did you check that the grader itself is reliable?
- What is the difference between a source existing and a source supporting the claim?
- Give one change you made because of the scores, with the numbers before and after.

**Production**

- How much does one question cost, and what are the two biggest parts of that cost?
- What is prompt caching, and what would silently break it?
- What happens when NSE is down?
- How do you protect the public demo from abuse and from text inside fetched pages that tries to instruct the model?

## Costs to expect

- **Model API:** the only real cost. Development and evaluation runs will use paid tokens. A budget is set before milestone 2 and tracked from the run traces. The model and effort level are configuration values, and the evaluation compares cheaper settings before the public demo is opened.
- **Hosting:** one small EC2 instance.
- **Everything else** (data sources, embedding model, database) is free.

## Open questions to settle before milestone 1

1. The final project name.
2. The 15 companies for annual report ingestion (suggested: large, well-known names across banking, IT, auto, energy and consumer goods).
3. The monthly budget for model API use during development.
