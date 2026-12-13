"""Turn text into vectors that can be compared by meaning.

The model runs on this machine (no API key, no per-call cost). It is loaded on first use
because loading takes a few seconds and many commands never need it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384


class Embedder(Protocol):
    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]:
        """Queries and passages are embedded differently by this model family."""
        ...


class FastEmbedder:
    def __init__(self, cache_dir: Path | None = None) -> None:
        self._cache_dir = cache_dir
        self._model = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(
                MODEL_NAME, cache_dir=str(self._cache_dir) if self._cache_dir else None
            )
        return self._model

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._load().embed(texts, batch_size=32)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._load().query_embed(text))).tolist()
