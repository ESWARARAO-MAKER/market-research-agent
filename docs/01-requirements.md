# 01 — Requirements

Name: **Market Research Agent**.

## 1. Why this project exists

This is a portfolio project that shows how an AI agent can be built, measured and explained. The author's earlier work is private, so a reviewer cannot open it. This project is the part anyone can open: a public repository, and numbers that show the system was measured and not only built.

It must therefore show four things a reviewer looks for in an AI engineering project:

1. Agent design: tools, the agent loop, and when *not* to add more agents.
2. Retrieval (RAG) over real documents, with citations.
3. Evaluation: a repeatable way to measure whether answers are correct.
4. Production habits: tracing, cost tracking, tests, CI and deployment.

## 2. What the product does

A user asks a question about a company listed on the NSE. The agent gathers public information and replies with a short answer in which every factual claim links to its source.

Example questions:

- "What did Tata Motors announce to the exchange this month?"
- "How has HDFC Bank's net interest margin changed over the last three years, according to its annual reports?"
- "Summarise the main risks Infosys lists in its latest annual report."
- "What is the news around Adani Ports this week, and which items are confirmed by exchange filings?"

## 3. What it must not do

- **No investment advice.** It never says buy, sell, hold, or gives a price target. In India, giving investment advice or research recommendations to the public is regulated by SEBI. Questions asking for advice get a polite refusal plus the facts the agent can provide.
- **No answers without sources.** If the tools return nothing useful, the agent says it could not find the information. It does not answer from the model's memory.
- **No trading features.** No orders, no broker connections, no live signals.
- **No company code.** Every line is written new for this project. Nothing is copied from any employer's or client's repositories, including prompts and data schemas.

## 4. Users

| User | What they want |
|---|---|
| A reviewer or hiring manager | To open a link, ask one question, and see a cited answer and how it was produced, within a minute. |
| An engineer reviewing the repository | To see clean structure, tests, an evaluation report and honest documentation of limits. |
| The author | To explain every design choice, with numbers. |

## 5. Functional requirements

| ID | Requirement |
|---|---|
| F1 | Resolve a company name or ticker to one NSE-listed company; ask the user when it is ambiguous. |
| F2 | Fetch recent corporate announcements for a company. |
| F3 | Fetch recent news about a company, with publisher and date. |
| F4 | Fetch end-of-day price history. |
| F5 | Search inside ingested annual reports and return passages with page numbers. |
| F6 | Produce an answer in which each factual claim carries a citation to a source the tools returned. |
| F7 | Check citations after the answer is written: every cited source must exist in the evidence gathered in that run. |
| F8 | Decline advice requests and say plainly when information was not found. |
| F9 | Expose the agent through a command line tool, an HTTP API with streaming, and a small web page. |
| F10 | Show, for each answer, the tool calls made, their timing, token use and cost. |

## 6. Quality requirements

| ID | Requirement | Target for version 1 |
|---|---|---|
| Q1 | Answer correctness on the evaluation set | Measured and published. First target: 80% or better. |
| Q2 | Citation precision (the cited source really supports the claim) | 90% or better. |
| Q3 | Correct refusals on advice and unanswerable questions | 95% or better. |
| Q4 | Time to a full answer for a typical question | Measured and published (median and 90th percentile). |
| Q5 | Cost per question | Measured and published. |
| Q6 | Public demo spend | Hard daily cap and per-visitor rate limit. |

The targets are starting goals. The honest measured numbers go in the README even if they miss the target, together with what was tried to improve them. A measured 74% with an explanation is worth more in an interview than a claimed 95%.

## 7. Data sources

All sources are public files or open APIs that accept a plain client which identifies itself honestly. Each one is wrapped behind an interface, rate limited and allowed to fail without breaking the answer.

| Data | Source | Notes |
|---|---|---|
| Company list and tickers | NSE equity list (public CSV file) | Copied into the database, refreshed weekly. |
| Corporate announcements | NSE announcements RSS feed (published by NSE for feed readers) | The feed carries only the latest items, so a scheduled job copies it into the database every few minutes. History exists from the first sync onward. |
| News | GDELT DOC API (an open index of world news) | Headline, publisher, date and link only. Limited to one request every 5 seconds, so results are cached. |
| Prices | NSE daily price file ("bhavcopy", public CSV file) | End-of-day prices, copied into the database once a day. Not live. |
| Annual reports | PDF files from company investor pages | Ingested ahead of time for a fixed starting set of about 15 large companies. |

Rules for all sources: identify the client honestly, never pretend to be a browser, keep request rates low, and follow each site's terms. If a source refuses this client or its terms forbid this use, it is not used.

Three sources from the first draft were dropped under these rules:

- **The NSE website's announcements API** blocks plain scripts, and getting around that block would mean imitating a browser. The official RSS feed is used instead.
- **Google News RSS** states in the feed itself that it is only for personal feed readers. GDELT is used instead.
- **Yahoo Finance** through `yfinance` is unofficial scraping. NSE's own daily price file is used instead. This means no fundamentals in version 1; figures such as revenue and margins come from annual reports.

## 8. Out of scope for version 1

- Live tick data and intraday analysis.
- Options and derivatives analysis.
- User accounts and saved history.
- Languages other than English.
- Any company outside the ingested set for annual report questions (announcements, news and prices work for any NSE company).

## 9. Success criteria

The project is finished when all of these are true:

1. A public link answers the four example questions above with correct citations.
2. The README shows an evaluation table with real numbers for Q1 to Q5.
3. CI runs tests and a small evaluation on every push.
4. The author can explain, without notes, every item in the "What the author should be able to explain" list in `04-build-plan.md`.
