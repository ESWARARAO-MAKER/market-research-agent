"""Split the text of one page into overlapping passages."""

from __future__ import annotations

# About 300 words is roughly 400 tokens, which fits the embedding model's 512-token limit
# even for number-heavy pages. (A longer passage would be silently cut off when embedded.)
CHUNK_WORDS = 300
OVERLAP_WORDS = 50
MIN_WORDS = 40  # shorter passages are page headers, captions or empty pages


def split_page(
    text: str,
    chunk_words: int = CHUNK_WORDS,
    overlap_words: int = OVERLAP_WORDS,
    min_words: int = MIN_WORDS,
) -> list[str]:
    """Windows of `chunk_words` words, each starting `chunk_words - overlap_words` after the last.

    A passage never crosses a page, so each one has exactly one page number.
    Line breaks become spaces: the reader gives up table layout in exchange for plain text.
    """
    if overlap_words >= chunk_words:
        raise ValueError("overlap must be smaller than the passage length")
    words = text.split()
    step = chunk_words - overlap_words
    passages: list[str] = []
    start = 0
    while True:
        window = words[start : start + chunk_words]
        if len(window) >= min_words:
            passages.append(" ".join(window))
        if start + chunk_words >= len(words):
            return passages
        start += step
