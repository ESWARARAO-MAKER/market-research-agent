"""Everything a run has learned, with ids that are unique within the run."""

from __future__ import annotations

from dataclasses import replace

from mra.models import Source, ToolResult


class Evidence:
    def __init__(self) -> None:
        self.by_id: dict[str, Source] = {}
        self._by_identity: dict[tuple[str, str, str], str] = {}

    def register(self, result: ToolResult) -> str:
        """Give every source in a tool result its id and return the text for the model.

        A source already seen in this run (same kind, link and title) keeps its first id,
        so asking for the same data twice does not create two citations.
        """
        lines = [result.summary]
        for source, text in result.items:
            identity = (source.kind, source.url, source.title)
            source_id = self._by_identity.get(identity)
            if source_id is None:
                source_id = f"S{len(self.by_id) + 1}"
                self._by_identity[identity] = source_id
                self.by_id[source_id] = replace(source, id=source_id)
            lines.append(f"[{source_id}] {text}")
        return "\n".join(lines)

    @property
    def ids(self) -> set[str]:
        return set(self.by_id)

    def listing(self) -> str:
        """One line per source, for the answer given when a run is stopped early."""
        return "\n".join(f"[{s.id}] {s.title} ({s.publisher}) {s.url}" for s in self.by_id.values())
