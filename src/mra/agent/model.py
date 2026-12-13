"""The one place that talks to the Claude API.

The loop depends on the small `ModelClient` interface, so tests can replace this class
with a scripted fake and run the whole loop without a network or any cost.
"""

from __future__ import annotations

from typing import Any, Protocol

import anthropic

MAX_TOKENS = 16000  # one non-streaming request; streaming arrives with the web page
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ModelClient(Protocol):
    model: str
    effort: str

    def create(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        allow_tools: bool = True,
    ) -> Any: ...


class AnthropicModel:
    def __init__(self, client: anthropic.Anthropic, model: str, effort: str) -> None:
        self._client = client
        self.model = model
        self.effort = effort

    def create(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        allow_tools: bool = True,
    ) -> Any:
        extra: dict[str, Any] = {}
        if not allow_tools:
            extra["tool_choice"] = {"type": "none"}
        return self._client.beta.messages.create(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=tools,
            messages=messages,
            # Thinking is left at the model's default (adaptive); depth is set by effort.
            output_config={"effort": self.effort},
            # Cache the stable start of the request (tools and system prompt).
            cache_control={"type": "ephemeral"},
            # If a safety classifier declines, the API retries on its default substitute
            # model inside the same call. Models without fallbacks simply ignore this.
            betas=[FALLBACK_BETA],
            fallbacks="default",
            **extra,
        )
