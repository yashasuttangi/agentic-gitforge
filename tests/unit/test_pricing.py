"""Cost of a model call from its model and usage."""

import pytest

from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import ModelCallLogged
from gitforge.proxy.calllog import CallRecord
from gitforge.proxy.pricing import (
    PRICES,
    UsageTotals,
    call_cost,
    logged_usage,
    priced_model,
)
from gitforge.proxy.providers.base import Usage


@pytest.mark.parametrize(
    ("model", "key"),
    [
        ("claude-haiku-5-5", "claude-haiku-5-5"),
        ("claude-opus-5-5", "claude-opus-5-5"),
        ("claude-opus-5", "claude-opus-5"),
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),  # dated snapshot id
        ("anthropic.claude-sonnet-5-5", "claude-sonnet-5-5"),  # Bedrock prefix
        ("claude-opus-4-5@20251101", None),  # not in the table: unpriced, not guessed
        ("scripted", None),
    ],
)
def test_priced_model(model: str, key: str | None) -> None:
    assert priced_model(model) == key


def test_cost_counts_every_part_of_the_prompt() -> None:
    # One Claude Code call on Claude Haiku 5.5 ($0.10 in, $0.50 out per MTok; prompt < 100K).
    usage = Usage(
        input_tokens=2,
        cache_creation_input_tokens=1_969,  # 1.25x input
        cache_read_input_tokens=23_403,  # 0.1x input
        output_tokens=140,
    )
    expected = (2 * 0.10 + 1_969 * 0.125 + 23_403 * 0.01 + 140 * 0.50) / 1e6
    assert call_cost("claude-haiku-5-5", usage) == pytest.approx(expected)


def test_newest_models_have_cheaper_cache_reads() -> None:
    reads = Usage(cache_read_input_tokens=1_000_000)
    assert call_cost("claude-opus-5-5", reads) == pytest.approx(0.20)  # 0.05x of $4
    assert call_cost("claude-fable-5-2", reads) == pytest.approx(0.20)  # 0.025x of $8
    assert call_cost("claude-opus-5", reads) == pytest.approx(0.50)  # 0.1x of $5


def test_one_hour_cache_writes_cost_double() -> None:
    usage = Usage(cache_creation_input_tokens=1_000_000, cache_write_1h_tokens=400_000)
    assert call_cost("claude-sonnet-5-5", usage) == pytest.approx(0.6 * 2.5 + 0.4 * 4.0)


def test_haiku_long_prompts_use_the_second_rate_card() -> None:
    short = Usage(input_tokens=100_000, output_tokens=1_000)
    long = Usage(input_tokens=60_000, cache_read_input_tokens=40_001, output_tokens=1_000)
    assert call_cost("claude-haiku-5-5", short) == pytest.approx((100_000 * 0.10 + 500) / 1e6)
    expected_long = (60_000 * 0.50 + 40_001 * 0.05 + 1_000 * 2.50) / 1e6
    assert call_cost("claude-haiku-5-5", long) == pytest.approx(expected_long)


def test_fast_mode_doubles_the_price() -> None:
    usage = Usage(input_tokens=1_000_000, speed="fast")
    assert call_cost("claude-opus-5-5", usage) == pytest.approx(8.0)


def test_unknown_models_are_unpriced() -> None:
    assert call_cost("gpt-x", Usage(input_tokens=5)) is None
    assert call_cost(None, Usage(input_tokens=5)) is None


def test_every_price_follows_the_cache_write_multipliers() -> None:
    for price in PRICES.values():
        assert price.cache_write_5m == pytest.approx(price.input * 1.25)
        assert price.cache_write_1h == pytest.approx(price.input * 2.0)
        assert price.cache_read <= price.input * 0.1 + 1e-9


def test_logged_usage_recovers_ttl_split_and_speed() -> None:
    usage = Usage(cache_creation_input_tokens=100)
    split = {"ephemeral_5m_input_tokens": 70, "ephemeral_1h_input_tokens": 30}
    response = {"usage": {"cache_creation": split, "speed": "fast"}}
    completed = logged_usage(usage, response)
    assert (completed.cache_write_1h_tokens, completed.speed) == (30, "fast")
    assert logged_usage(usage, None) == usage


def test_totals_and_hook_events() -> None:
    from gitforge.entities.versions import VersionStore
    from gitforge.perception.service import PerceptionService
    from gitforge.proxy.inject import StalenessHook
    from gitforge.proxy.providers import get_adapter
    from gitforge.staleness.engine import StalenessEngine

    bus = EventBus()
    events = EventCollector(bus)
    hook = StalenessHook(get_adapter("anthropic"), PerceptionService(), StalenessEngine(bus),
                         VersionStore(), bus, set())  # fmt: skip
    usage = Usage(input_tokens=10, cache_creation_input_tokens=20, cache_read_input_tokens=30,
                  output_tokens=40)  # fmt: skip
    for model in ("claude-haiku-5-5", "scripted"):
        hook.after_call(
            CallRecord(
                agent_id="dev-1",
                provider="anthropic",
                method="POST",
                path="/v1/messages",
                status_code=200,
                stream=True,
                duration_ms=1,
                usage=usage,
                request={"model": model},
                response=None,
            ),
            None,
        )
    priced, unpriced = events.of(ModelCallLogged)
    assert (priced.model, priced.prompt_tokens) == ("claude-haiku-5-5", 60)
    assert priced.cost_usd == pytest.approx(call_cost("claude-haiku-5-5", usage))
    assert unpriced.cost_usd is None

    totals = UsageTotals()
    totals.add(usage, priced.cost_usd)
    totals.add(usage, None)
    assert (totals.calls, totals.prompt_tokens, totals.output_tokens) == (2, 120, 80)
    assert totals.describe_cost().endswith("(+1 calls to unpriced models)")
