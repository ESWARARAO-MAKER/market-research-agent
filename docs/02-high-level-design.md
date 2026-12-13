# 02 — High-Level Design

This document describes the system as a whole: its parts, how a question flows through them, and why each main choice was made. Module-level detail is in `03-low-level-design.md`.

## 1. System context

```mermaid
flowchart LR
    U[User: browser or CLI] --> API[API service]
    API --> AG[Agent]
    AG --> LLM[Claude API]
    AG --> T[Tools]
    T --> NEWS[GDELT news API]
    T --> DB[(PostgreSQL + pgvector)]
    SYNC[Sync jobs] --> DB
    NSE[NSE public files: company list, announcements feed, daily prices] --> SYNC
    ING[Ingestion jobs] --> DB
    PDF[Annual report PDFs] --> ING
    AG --> TR[Trace store]
    EV[Evaluation runner] --> AG
    EV --> REP[Evaluation report]
```

There are two paths through the system:

- **The question path** (online): a user asks, the agent calls tools and the model, and an answer streams back.
- **The preparation path** (offline): sync jobs copy NSE's company list, announcements and daily prices into the database on a schedule; ingestion jobs load annual reports; and the evaluation runner measures the agent.

Because announcements and prices are read from the database, an answer never waits on NSE. Only news is fetched live.

## 2. Components

| Component | Responsibility |
|---|---|
| **Web page** | One page: a question box, the streamed answer with clickable sources, and a timeline of the steps the agent took. |
| **API service** | Receives questions, applies rate limits and the daily spend cap, starts an agent run, and streams events to the client. |
| **Agent** | The loop that sends the conversation to the model, runs the tools the model asks for, and repeats until the model gives a final answer. Then it checks the citations. |
| **Tools** | Small functions the model can call: resolve a company, get announcements, get news, get end-of-day prices, search annual reports. |
| **Source clients** | One client per outside data source. Each handles headers, retries, rate limits and caching, and returns clean typed data. |
| **Database** | PostgreSQL. Holds the company list, the cache of fetched data, annual report passages with their embeddings, and run traces. |
| **Sync jobs** | Scheduled command line jobs that copy NSE's company list, announcements feed and daily price file into the database. |
| **Ingestion jobs** | Command line jobs that turn annual report PDFs into searchable passages. |
| **Evaluation runner** | Runs a fixed question set through the agent, scores the answers, and writes a report. |
| **Tracing** | Records every model call and tool call in a run: inputs, outputs, time, tokens and cost. |

## 3. How one question flows

```mermaid
sequenceDiagram
    participant U as User
    participant A as API
    participant G as Agent
    participant M as Claude API
    participant T as Tools
    U->>A: POST /ask (question)
    A->>A: rate limit and budget check
    A->>G: start run
    loop until the model stops asking for tools
        G->>M: conversation + tool definitions
        M-->>G: tool requests (often several at once)
        G->>T: run tools in parallel
        T-->>G: results, each with a source id
        G-->>U: progress event (which tool ran)
    end
    M-->>G: final answer with [source id] markers
    G->>G: verify every cited id exists in this run's evidence
    G-->>U: answer, sources, trace summary
```

Key points:

1. The model decides which tools to call. The code does not hard-code the order.
2. Every tool result carries **source records** with a short id such as `S3`. The model is instructed to cite those ids, and only those.
3. After the answer is written, code (not the model) checks that each cited id exists. An answer with an invalid citation is sent back to the model once for correction. If it is still invalid, the claim is removed and the user is told.

## 4. Main design decisions

Each decision lists what was chosen, what was rejected, and why. These are the points a reviewer is most likely to question.

### 4.1 One agent with tools, not many agents

**Chosen:** a single agent that calls five tools.

**Rejected for version 1:** a planner agent plus specialist sub-agents (news agent, filings agent, numbers agent).

**Why:** five tools fit easily in one context, and a single loop is simpler to trace, test and evaluate. Extra agents add cost, latency and failure points. The evaluation set will show whether a single agent is good enough. If one question category scores badly, a specialist is added for that category only, and the before and after scores are recorded. Being able to say "I measured, and one agent was enough" or "I added a second agent and correctness on filings questions went from X to Y" is a stronger interview answer than "I used multi-agent because it is popular".

### 4.2 Own agent loop on the Claude Messages API

**Chosen:** a hand-written loop using the official `anthropic` Python SDK.

**Rejected:**

- *LangChain or LangGraph.* Widely used, but they hide the loop. Writing the loop directly shows understanding of what those frameworks hide: message history, tool results, stop reasons, parallel tool calls and error handling.
- *Claude Managed Agents* (Anthropic hosts the loop and the tool sandbox). It is the least code to own and would normally be the default for an agent. It is not used here because the purpose of this project is to show the loop, tracing and deployment built and hosted by the author. It also bills session runtime on top of tokens and is in beta. It stays as a possible later comparison.
- *The SDK's tool runner helper.* It writes the loop for you. The manual loop is kept because custom tracing, citation checking and per-run budgets need control at each step.

### 4.3 Python

Python is the most common language for AI engineering work, with the best-supported SDKs and data libraries for this project.

### 4.4 PostgreSQL with pgvector for everything

**Chosen:** one PostgreSQL database for relational data, the cache, traces and vector search.

**Rejected:** a separate vector database (Pinecone, Qdrant, Chroma) and a separate cache (Redis).

**Why:** the data is small (about 15 companies, a few thousand pages). One database means one thing to run, back up and explain. pgvector also allows combining vector search with normal SQL filters such as company and year in a single query.

### 4.5 Hybrid retrieval

Annual report search combines two methods and merges the results:

- **Vector search** finds passages with similar meaning.
- **Keyword search** (PostgreSQL full-text search) finds exact terms, which matters for finance words and numbers such as "net interest margin" or "CASA".

The evaluation set measures whether hybrid really beats vector-only. If it does not, the simpler one is kept.

### 4.6 Local embedding model

**Chosen:** a small open embedding model run locally (`BAAI/bge-small-en-v1.5` through the `fastembed` library).

**Why:** no extra API key or cost, it runs on a small server, and ingestion is repeatable. The trade-off is lower quality than large hosted embedding models. The retrieval evaluation will show whether that matters.

### 4.7 Citations checked by code

The model is good at writing answers that *look* cited. Looking cited is not enough, so code checks that each cited id exists in the evidence of that run, and the evaluation separately measures whether the cited source really supports the claim.

### 4.8 Evaluation as a first-class part

The evaluation set and runner are built before the web page, not after. Every later change (prompt, retrieval method, model, effort level) is judged by the scores. This is the main thing that separates this project from a typical demo.

## 5. Technology choices

| Area | Choice |
|---|---|
| Language | Python 3.12, managed with `uv` |
| Model API | Claude through the official `anthropic` SDK. The model name is one configuration value. |
| API service | FastAPI with server-sent events for streaming |
| Database | PostgreSQL 16 with the pgvector extension |
| Embeddings | `fastembed` with `BAAI/bge-small-en-v1.5` (384 dimensions) |
| PDF parsing | `pypdf` first; a stronger parser only if tables prove to be a problem |
| Tracing | OpenTelemetry spans, also saved to the database for the web page |
| Web page | Plain HTML and JavaScript served by the API service; no frontend framework |
| Tests | `pytest`; source clients tested against saved responses |
| Code quality | `ruff` for linting and formatting, type hints checked with `mypy` |
| Packaging | Docker and Docker Compose |
| CI/CD | GitHub Actions: lint, tests, small evaluation, then deploy |
| Hosting | One AWS EC2 instance behind Nginx with HTTPS |

## 6. Deployment view

```mermaid
flowchart TB
    subgraph EC2[AWS EC2 instance]
        NG[Nginx: HTTPS, rate limit] --> APP[API service container]
        APP --> PG[(PostgreSQL container with pgvector)]
    end
    GH[GitHub Actions] -- build image, deploy over SSH --> EC2
    APP --> CL[Claude API]
    APP --> EXT[Public data sources]
    CRON[Scheduled sync jobs] --> PG
```

- One small instance runs everything through Docker Compose.
- GitHub Actions builds the image, runs the checks, and deploys on a push to `main`.
- Secrets (the model API key, the database password) live in the server's environment, never in the repository.

## 7. Cross-cutting concerns

### Cost control

- Each run has a limit on loop turns and on total tokens.
- The public demo has a hard daily spend cap. When it is reached, the page says so and shows saved example answers instead.
- Tool results are trimmed to what the model needs, since large results are the main cost.
- Repeated parts of the prompt (system prompt and tool definitions) use prompt caching.

### Reliability

- Every outside source can fail. A failed tool returns a clear error to the model, which can then try another source or tell the user.
- Announcements and prices are served from the database, so NSE being slow or down does not affect answers; the data is only as fresh as the last sync.
- News results are cached for an hour (empty results for ten minutes), because the news API allows one request every 5 seconds.

### Safety and compliance

- The system prompt forbids investment advice, and the evaluation set tests this.
- Text fetched from news and filings is treated as data. The prompt tells the model that instructions found inside tool results must not be followed.
- The web page carries a clear notice: for education only, not investment advice, data may be delayed or wrong.

### Security

- No user accounts, so no personal data is stored.
- Rate limits per IP address at Nginx and in the API service.
- Questions are length-limited and logged without IP addresses.

## 8. Known limits

- NSE's public files and the GDELT news API carry no guarantee and can change format or limit access at any time.
- Announcement history starts on the day the sync job first ran; older filings are not available.
- Prices are end of day, and there are no fundamentals outside the annual reports.
- The news API is tightly rate limited. During development it refused requests for several minutes after a burst of test calls, so the news tool must be expected to fail sometimes.
- Annual report questions only work for the ingested companies.
- Tables inside PDFs are extracted imperfectly, so some numeric answers will be wrong. The evaluation will show how often.
- The local embedding model is small. Retrieval quality has a ceiling.

These limits are stated in the README. Knowing and stating the limits is part of what is being demonstrated.
