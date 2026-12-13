"""What a run costs, worked out from the token counts the API reports.

Prices are US dollars per million tokens, copied from Anthropic's published list as of
2026-11. Cache writes are priced at 1.25 times the input price, which is the usual rate
for the five-minute cache; treat that one figure as an estimate. A model that is not in
the table is priced at the most expensive entry, so a budget limit errs on the safe side.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        return self.input * 1.25


PRICES: dict[str, Price] = {
    "claude-fable-5-2": Price(input=8.00, output=40.00, cache_read=0.20),
    "claude-opus-5-5": Price(input=4.00, output=20.00, cache_read=0.20),
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_read=0.10),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01),
}
_MOST_EXPENSIVE = max(PRICES.values(), key=lambda p: p.output)


def price_for(model: str) -> Price:
    return PRICES.get(model, _MOST_EXPENSIVE)


def cost_usd(
    model: str, *, input_tokens: int, cache_read: int, cache_write: int, output_tokens: int
) -> float:
    price = price_for(model)
    total = (
        input_tokens * price.input
        + cache_read * price.cache_read
        + cache_write * price.cache_write
        + output_tokens * price.output
    )
    return total / 1_000_000
