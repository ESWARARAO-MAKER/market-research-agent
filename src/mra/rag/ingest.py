"""Read one report PDF into the database: pages, then passages, then embeddings."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mra.db.repo import Repo
from mra.models import Document, NewPassage
from mra.rag.chunk import split_page
from mra.rag.embed import Embedder
from mra.rag.pdf import file_sha256, read_pages

BATCH_SIZE = 64


@dataclass(frozen=True)
class IngestResult:
    skipped: bool  # True when this exact file was already stored
    pages: int
    empty_pages: int  # pages with no usable text (scans, images, blank pages)
    passages: int
    seconds: float


def ingest_pdf(
    repo: Repo,
    embedder: Embedder,
    path: Path,
    *,
    symbol: str,
    fiscal_year: int,
    title: str,
    url: str,
    doc_type: str = "annual_report",
    progress: Callable[[int, int], None] | None = None,
) -> IngestResult:
    started = time.monotonic()
    if repo.get_company(symbol) is None:
        raise ValueError(f"{symbol} is not in the company list; run `mra sync companies` first")
    sha256 = file_sha256(path)
    if repo.has_document(sha256):
        return IngestResult(True, 0, 0, 0, time.monotonic() - started)

    pages = read_pages(path)
    located: list[tuple[int, str]] = []  # (page number from 1, passage text)
    empty_pages = 0
    for number, text in enumerate(pages, start=1):
        pieces = split_page(text)
        empty_pages += not pieces
        located += [(number, piece) for piece in pieces]

    passages: list[NewPassage] = []
    for start in range(0, len(located), BATCH_SIZE):
        batch = located[start : start + BATCH_SIZE]
        vectors = embedder.embed_passages([text for _, text in batch])
        passages += [
            NewPassage(page, text, vector)
            for (page, text), vector in zip(batch, vectors, strict=True)
        ]
        if progress:
            progress(len(passages), len(located))

    document = Document(symbol, doc_type, fiscal_year, title, url, sha256)
    repo.add_document(document, passages)
    return IngestResult(False, len(pages), empty_pages, len(passages), time.monotonic() - started)
