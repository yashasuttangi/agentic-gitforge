"""What a model call cost, from its model and token usage (Anthropic first-party API prices).

A call's prompt is billed in three parts: uncached input, cache writes (1.25x input for the
5-minute TTL, 2x for 1 hour) and cache reads (0.1x input on most models, less on the newest).
Claude Haiku 5.5 has a second rate card for prompts over 100K tokens, and fast mode doubles
the price. Prices change: ``PRICES_AS_OF`` dates this table, and calls to a model not listed
are counted as unpriced rather than guessed.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from gitforge.proxy.providers.base import Usage

PRICES_AS_OF = "2026-11-03"
FAST_MODE_MULTIPLIER = 2.0


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write_5m: float
    cache_write_1h: float


def standard(input: float, output: float, cache_read: float | None = None) -> Price:
    """A rate card with the usual cache multipliers (reads 0.1x unless given)."""
    read = input * 0.1 if cache_read is None else cache_read
    return Price(input, output, read, input * 1.25, input * 2.0)


PRICES: dict[str, Price] = {
    "claude-fable-5-2": standard(8.00, 40.00, cache_read=0.20),
    "claude-mythos-5-2": standard(8.00, 40.00, cache_read=0.20),
    "claude-fable-5-1": standard(10.00, 50.00, cache_read=0.25),
    "claude-mythos-5-1": standard(10.00, 50.00, cache_read=0.25),
    "claude-fable-5": standard(10.00, 50.00, cache_read=1.00),
    "claude-mythos-5": standard(10.00, 50.00, cache_read=1.00),
    "claude-opus-5-5": standard(4.00, 20.00, cache_read=0.20),
    "claude-opus-5": standard(5.00, 25.00),
    "claude-opus-4-8": standard(5.00, 25.00),
    "claude-opus-4-7": standard(5.00, 25.00),
    "claude-opus-4-6": standard(5.00, 25.00),
    "claude-sonnet-5-5": standard(2.00, 10.00, cache_read=0.10),
    "claude-sonnet-5": standard(2.00, 10.00),
    "claude-sonnet-4-6": standard(3.00, 15.00),
    "claude-haiku-5-5": standard(0.10, 0.50),
    "claude-haiku-4-5": standard(1.00, 5.00),
}
LONG_PROMPT_PRICES: dict[str, tuple[int, Price]] = {
    # model -> (prompt tokens above which the second rate card applies, that rate card)
    "claude-haiku-5-5": (100_000, standard(0.50, 2.50)),
}


def logged_usage(usage: Usage, response: Mapping[str, Any] | None) -> Usage:
    """``usage`` completed from a logged response body (logs written before the TTL split
    and speed were recorded still carry them in ``response.usage``)."""
    raw = (response or {}).get("usage")
    if not isinstance(raw, dict):
        return usage
    breakdown = raw.get("cache_creation")
    write_1h = usage.cache_write_1h_tokens
    if not write_1h and isinstance(breakdown, dict):
        value = breakdown.get("ephemeral_1h_input_tokens")
        write_1h = value if isinstance(value, int) else 0
    speed = usage.speed or (raw["speed"] if isinstance(raw.get("speed"), str) else "")
    return replace(usage, cache_write_1h_tokens=write_1h, speed=str(speed))


def priced_model(model: str) -> str | None:
    """The price-table key for a request's ``model``, tolerating platform prefixes
    (``anthropic.``), version suffixes (``@...``) and dated snapshot ids."""
    name = model.strip().lower().removeprefix("anthropic.").split("@", 1)[0]
    if name in PRICES:
        return name
    candidates = [key for key in PRICES if name.startswith(key + "-")]
    return max(candidates, key=len) if candidates else None


def call_cost(model: str | None, usage: Usage) -> float | None:
    """The call's cost in US dollars, or ``None`` when the model's price is unknown."""
    key = priced_model(model) if model else None
    if key is None:
        return None
    price = PRICES[key]
    long_prompt = LONG_PROMPT_PRICES.get(key)
    if long_prompt is not None and usage.prompt_tokens > long_prompt[0]:
        price = long_prompt[1]
    write_1h = min(usage.cache_write_1h_tokens, usage.cache_creation_input_tokens)
    write_5m = usage.cache_creation_input_tokens - write_1h
    dollars = (
        usage.input_tokens * price.input
        + write_5m * price.cache_write_5m
        + write_1h * price.cache_write_1h
        + usage.cache_read_input_tokens * price.cache_read
        + usage.output_tokens * price.output
    ) / 1_000_000
    return dollars * FAST_MODE_MULTIPLIER if usage.speed == "fast" else dollars


@dataclass
class UsageTotals:
    """Token usage and cost summed over calls."""

    calls: int = 0
    input_tokens: int = 0  # uncached
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0  # of the priced calls
    unpriced_calls: int = 0

    def add(self, usage: Usage, cost: float | None) -> None:
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.cache_write_tokens += usage.cache_creation_input_tokens
        self.cache_read_tokens += usage.cache_read_input_tokens
        self.output_tokens += usage.output_tokens
        if cost is None:
            self.unpriced_calls += 1
        else:
            self.cost_usd += cost

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens

    def describe_cost(self) -> str:
        text = f"${self.cost_usd:.4f}"
        if self.unpriced_calls:
            text += f" (+{self.unpriced_calls} calls to unpriced models)"
        return text
