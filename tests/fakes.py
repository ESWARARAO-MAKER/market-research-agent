"""A scripted stand-in for the model, so the agent loop can be tested without the network."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"


@dataclass
class Usage:
    input_tokens: int = 100
    output_tokens: int = 50
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class StopDetails:
    category: str | None = None


@dataclass
class Response:
    stop_reason: str
    content: list[Any]
    usage: Usage = field(default_factory=Usage)
    stop_details: StopDetails | None = None


def say(text: str, usage: Usage | None = None) -> Response:
    return Response("end_turn", [TextBlock(text)], usage or Usage())


def call(*tools: ToolUseBlock, text: str = "") -> Response:
    content: list[Any] = [TextBlock(text)] if text else []
    return Response("tool_use", [*content, *tools])


def use(id: str, name: str, **tool_input: Any) -> ToolUseBlock:
    return ToolUseBlock(id=id, name=name, input=tool_input)


class FakeModel:
    """Returns the scripted responses in order and remembers what it was sent."""

    def __init__(self, *responses: Response | Exception, model: str = "claude-opus-5-5") -> None:
        self._responses = list(responses)
        self.model = model
        self.effort = "medium"
        self.requests: list[dict[str, Any]] = []

    def create(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        allow_tools: bool = True,
    ) -> Response:
        # Copy the list: the loop keeps appending to the original after this call.
        self.requests.append(
            {
                "system": system,
                "tools": tools,
                "messages": list(messages),
                "allow_tools": allow_tools,
            }
        )
        if not self._responses:
            raise AssertionError("the loop asked the model for more responses than were scripted")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class HashingEmbedder:
    """A test embedder: each word is hashed into one of 64 slots, so texts sharing words are close.

    It is not meaningful like a real model, but it is deterministic and instant, and it lets
    tests check that the search plumbing (ranking, filters, merging) behaves correctly.
    """

    DIMENSIONS = 64

    def _vector(self, text: str) -> list[float]:
        import hashlib

        from mra.rag.terms import query_terms

        vector = [0.0] * self.DIMENSIONS
        for word in query_terms(text):
            slot = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.DIMENSIONS
            vector[slot] += 1.0
        norm = sum(x * x for x in vector) ** 0.5 or 1.0
        return [x / norm for x in vector]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)
