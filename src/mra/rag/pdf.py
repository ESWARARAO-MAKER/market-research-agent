"""Read a PDF file: its fingerprint and the text of each page."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pypdf import PdfReader


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_pages(path: Path) -> list[str]:
    """The text of every page, in order. A page that cannot be read gives an empty string."""
    reader = PdfReader(path)
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - one damaged page must not stop a 600-page report
            pages.append("")
    return pages
