"""Limits that stop a run which is going on too long or costing too much."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Budget:
    max_turns: int = 8  # calls to the model
    max_prompt_tokens: int = 60_000  # all input tokens sent over the run, cached or not
    max_seconds: float = 60.0
    max_cost_usd: float = 0.50

    def exceeded(
        self, *, turns: int, prompt_tokens: int, seconds: float, cost_usd: float
    ) -> str | None:
        """Describe the first limit that has been reached, or return None."""
        if turns >= self.max_turns:
            return f"{self.max_turns} model calls"
        if prompt_tokens >= self.max_prompt_tokens:
            return f"{self.max_prompt_tokens:,} input tokens"
        if seconds >= self.max_seconds:
            return f"{self.max_seconds:.0f} seconds"
        if cost_usd >= self.max_cost_usd:
            return f"${self.max_cost_usd:.2f} cost"
        return None
