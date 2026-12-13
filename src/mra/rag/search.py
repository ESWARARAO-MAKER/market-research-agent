"""Find the passages of a company's reports that best match a question.

Two searches run side by side. One compares meaning (vectors), so "profit" can find
"net income". The other compares words, so an exact figure or name is not missed. Their
two ranked lists are merged with reciprocal rank fusion.
"""

from __future__ import annotations

from mra.db.repo import Repo
from mra.models import PassageHit
from mra.rag.embed import Embedder

CANDIDATES = 20  # taken from each of the two searches
RESULTS = 6  # returned after merging
RRF_K = 60  # the constant from the original reciprocal rank fusion paper


def fuse(rankings: list[list[PassageHit]], k: int = RRF_K) -> list[PassageHit]:
    """Merge ranked lists: a passage scores 1 / (k + rank) in each list; scores are added.

    A passage that both searches rank well beats one that only a single search likes.
    """
    scores: dict[int, float] = {}
    by_id: dict[int, PassageHit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.passage_id] = scores.get(hit.passage_id, 0.0) + 1.0 / (k + rank)
            by_id[hit.passage_id] = hit
    # Equal scores keep the lower id first so results are repeatable.
    ordered = sorted(scores, key=lambda pid: (-scores[pid], pid))
    return [by_id[pid] for pid in ordered]


def search(
    repo: Repo,
    embedder: Embedder,
    symbol: str,
    query: str,
    fiscal_year: int | None = None,
    *,
    mode: str = "hybrid",
    limit: int = RESULTS,
) -> list[PassageHit]:
    """`mode` is "hybrid" or "vector"; the evaluation compares the two."""
    if mode not in ("hybrid", "vector"):
        raise ValueError(f"unknown search mode '{mode}'")
    by_meaning = repo.search_by_vector(symbol, embedder.embed_query(query), fiscal_year, CANDIDATES)
    if mode == "vector":
        return by_meaning[:limit]
    by_words = repo.search_by_text(symbol, query, fiscal_year, CANDIDATES)
    return fuse([by_meaning, by_words])[:limit]
