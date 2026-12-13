"""Turn a question into the words a text search should look for."""

from __future__ import annotations

import re

# Words that carry no meaning for a search. PostgreSQL drops its own list as well;
# the in-memory test repository uses this one so both behave alike.
STOP_WORDS = frozenset(
    "a an and are as at be by for from has have how in is it its of on or that the this "
    "to was were what when which who why will with did does do".split()
)


def query_terms(query: str) -> list[str]:
    """Lower-case letters and digits only, stop words removed, duplicates removed."""
    seen: dict[str, None] = {}
    for word in re.findall(r"[A-Za-z0-9]+", query.lower()):
        if word not in STOP_WORDS:
            seen[word] = None
    return list(seen)
