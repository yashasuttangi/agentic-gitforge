"""Metrics of one evaluation run, computed from its event log.

The seeded collision is classified by the *first* stage that surfaced it to an agent
(DEVELOPMENT.md §2):

    predicted       a claim on a collision entity was refused, or a claim warning delivered
    detected        a pending or confirmed notice about a collision entity was delivered
    merge conflict  a merge of the scenario conflicted
    tests           a merge was rejected because the tests failed
    clean           nothing surfaced it and the final result is correct (e.g. Weave merged it)
    escaped         nothing surfaced it and the final result is broken

Wasted work is reported as *rework* (rejected submissions an agent had to redo) and *stale
calls* (model calls made while code in context had changed without the agent being told).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from gitforge.events.models import (
    AgentExited,
    ClaimRejected,
    EngineError,
    Event,
    MergeAccepted,
    MergeConflictDetected,
    MergeRejected,
    ModelCallLogged,
    ModelCallPerceived,
    NoticeDelivered,
    ResolverFinished,
    StalenessDetected,
    StalenessKind,
)
from gitforge.merge.queue import RejectReason
from gitforge.proxy.pricing import PRICES as MODEL_PRICES

# USD per million tokens (input, output), Anthropic first-party rates as of 2026-11.
PRICES: dict[str, tuple[float, float]] = {  # input, output per MTok (the fake model has no cache)
    model: (MODEL_PRICES[model].input, MODEL_PRICES[model].output)
    for model in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
}
DEFAULT_PRICE_MODEL = "claude-haiku-5-5"


class Stage(StrEnum):
    PREDICTED = "predicted"
    DETECTED = "detected"
    CONFLICT = "merge conflict"
    TESTS = "tests"
    CLEAN = "clean"
    ESCAPED = "escaped"


STAGE_ORDER = list(Stage)


@dataclass(frozen=True)
class FinalCheck:
    """The final target branch: the repo's tests and the scenario's acceptance tests."""

    tests_passed: bool
    acceptance_passed: bool
    output: str = ""

    @property
    def ok(self) -> bool:
        return self.tests_passed and self.acceptance_passed


@dataclass(frozen=True)
class RunMetrics:
    first_stage: Stage
    final_ok: bool
    final_tests_passed: bool
    acceptance_passed: bool
    claims_rejected: int
    notices_predicted: int  # claim warnings delivered
    notices_detected: int  # pending/confirmed notices delivered
    notices_other: int  # delivered notices about other changed entities
    staleness_detected: int  # staleness events, delivered or not
    merges_accepted: int
    broken_landed: int  # merges that landed with failing tests
    rejected_tests: int
    rejected_conflict: int
    resolved_by_resolver: int
    rework: int
    stale_calls: int
    stale_tokens: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    est_cost_usd: float
    agents_failed: list[str] = field(default_factory=list)
    engine_errors: int = 0


def compute_metrics(
    events: Iterable[Event],
    collision_entities: Iterable[str],
    final: FinalCheck,
    price_model: str = DEFAULT_PRICE_MODEL,
) -> RunMetrics:
    events = list(events)
    collision = set(collision_entities)
    tokens = {e.call_id: e.input_tokens + e.output_tokens for e in _of(events, ModelCallLogged)}
    stale_calls = [e.call_id for e in _of(events, ModelCallPerceived) if e.stale]
    delivered = _of(events, NoticeDelivered)
    rejected = _of(events, MergeRejected)
    input_tokens = sum(e.input_tokens for e in _of(events, ModelCallLogged))
    output_tokens = sum(e.output_tokens for e in _of(events, ModelCallLogged))
    price_in, price_out = PRICES[price_model]

    return RunMetrics(
        first_stage=first_stage(events, collision, final.ok),
        final_ok=final.ok,
        final_tests_passed=final.tests_passed,
        acceptance_passed=final.acceptance_passed,
        claims_rejected=len(_of(events, ClaimRejected)),
        notices_predicted=sum(1 for e in delivered if e.kind is StalenessKind.PREDICTED),
        notices_detected=sum(1 for e in delivered if e.kind is not StalenessKind.PREDICTED),
        notices_other=sum(1 for e in delivered if e.entity_id not in collision),
        staleness_detected=len(_of(events, StalenessDetected)),
        merges_accepted=len(_of(events, MergeAccepted)),
        broken_landed=sum(1 for e in _of(events, MergeAccepted) if not e.tests_passed),
        rejected_tests=sum(1 for e in rejected if e.reason == RejectReason.TESTS),
        rejected_conflict=sum(1 for e in rejected if e.reason == RejectReason.CONFLICT),
        resolved_by_resolver=sum(1 for e in _of(events, ResolverFinished) if e.resolved),
        rework=sum(1 for e in rejected if e.reason in set(RejectReason)),
        stale_calls=len(stale_calls),
        stale_tokens=sum(tokens.get(c, 0) for c in stale_calls),
        model_calls=len(tokens),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        est_cost_usd=(input_tokens * price_in + output_tokens * price_out) / 1e6,
        agents_failed=sorted(e.agent_id for e in _of(events, AgentExited) if e.returncode != 0),
        engine_errors=len(_of(events, EngineError)),
    )


def first_stage(events: Iterable[Event], collision: set[str], final_ok: bool) -> Stage:
    for event in events:
        stage = _stage_of(event, collision)
        if stage is not None:
            return stage
    return Stage.CLEAN if final_ok else Stage.ESCAPED


def _stage_of(event: Event, collision: set[str]) -> Stage | None:
    match event:
        case ClaimRejected() if event.entity_id in collision:
            return Stage.PREDICTED
        case NoticeDelivered() if event.entity_id in collision:
            return Stage.PREDICTED if event.kind is StalenessKind.PREDICTED else Stage.DETECTED
        case MergeConflictDetected():
            return Stage.CONFLICT
        case MergeRejected() if event.reason == RejectReason.TESTS:
            return Stage.TESTS
    return None


def _of[E: Event](events: list[Event], kind: type[E]) -> list[E]:
    return [e for e in events if isinstance(e, kind)]
