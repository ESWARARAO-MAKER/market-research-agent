-- Safe to run more than once.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS companies (
    symbol      TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    isin        TEXT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Exchange announcements, collected from the NSE feed over time.
-- The feed only carries the latest items, so history exists from the first sync onward.
CREATE TABLE IF NOT EXISTS announcements (
    url           TEXT PRIMARY KEY,
    company_name  TEXT NOT NULL,
    symbol        TEXT,                      -- NULL when the name matched no listed company
    subject       TEXT NOT NULL,
    description   TEXT NOT NULL,
    published_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS announcements_symbol_time_idx
    ON announcements (symbol, published_at DESC);

-- End-of-day prices from the NSE daily file.
CREATE TABLE IF NOT EXISTS daily_prices (
    symbol        TEXT NOT NULL,
    day           DATE NOT NULL,
    prev_close    DOUBLE PRECISION NOT NULL,
    open          DOUBLE PRECISION NOT NULL,
    high          DOUBLE PRECISION NOT NULL,
    low           DOUBLE PRECISION NOT NULL,
    close         DOUBLE PRECISION NOT NULL,
    volume        BIGINT NOT NULL,
    delivery_pct  DOUBLE PRECISION,
    PRIMARY KEY (symbol, day)
);
CREATE INDEX IF NOT EXISTS daily_prices_day_idx ON daily_prices (day);

-- Short-lived cache for sources that are queried live (news).
CREATE TABLE IF NOT EXISTS fetch_cache (
    cache_key   TEXT PRIMARY KEY,
    payload     JSONB NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);

-- One row per question asked, and the timed steps inside it.
CREATE TABLE IF NOT EXISTS runs (
    id                  UUID PRIMARY KEY,
    question            TEXT NOT NULL,
    answer              TEXT,
    status              TEXT NOT NULL,      -- ok | refused | error | budget
    model               TEXT NOT NULL,
    effort              TEXT NOT NULL,
    input_tokens        INT NOT NULL DEFAULT 0,
    cache_read_tokens   INT NOT NULL DEFAULT 0,
    cache_write_tokens  INT NOT NULL DEFAULT 0,
    output_tokens       INT NOT NULL DEFAULT 0,
    cost_usd            NUMERIC(10,5) NOT NULL DEFAULT 0,
    duration_ms         INT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS spans (
    id           BIGSERIAL PRIMARY KEY,
    run_id       UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,             -- model | tool | verify
    name         TEXT NOT NULL,
    started_at   TIMESTAMPTZ NOT NULL,
    duration_ms  INT NOT NULL,
    input        JSONB,
    output       JSONB,
    error        TEXT
);
CREATE INDEX IF NOT EXISTS spans_run_idx ON spans (run_id);

-- Annual reports, read page by page into short passages that can be searched.
CREATE TABLE IF NOT EXISTS documents (
    id          BIGSERIAL PRIMARY KEY,
    symbol      TEXT NOT NULL REFERENCES companies(symbol),
    doc_type    TEXT NOT NULL,
    fiscal_year INT  NOT NULL,             -- year the fiscal year ends in: FY2025-26 is 2026
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    sha256      TEXT NOT NULL UNIQUE       -- the same file is never ingested twice
);

CREATE TABLE IF NOT EXISTS passages (
    id          BIGSERIAL PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page        INT  NOT NULL,             -- PDF page number, counted from 1
    text        TEXT NOT NULL,
    embedding   vector(384) NOT NULL,      -- BAAI/bge-small-en-v1.5
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX IF NOT EXISTS passages_embedding_idx
    ON passages USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS passages_tsv_idx ON passages USING gin (tsv);
CREATE INDEX IF NOT EXISTS passages_document_idx ON passages (document_id);

-- Calls made per day to providers with a daily limit (GNews: 100 on the free plan).
CREATE TABLE IF NOT EXISTS api_usage (
    provider  TEXT NOT NULL,
    day       DATE NOT NULL,
    calls     INT  NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day)
);
