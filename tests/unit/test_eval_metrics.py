"""Run classification and counts, from synthetic event logs."""

from gitforge.eval.metrics import FinalCheck, Stage, compute_metrics, first_stage
from gitforge.events.models import (
    AgentExited,
    ClaimRejected,
    Event,
    MergeAccepted,
    MergeConflictDetected,
    MergeRejected,
    ModelCallLogged,
    ModelCallPerceived,
    NoticeDelivered,
    StalenessKind,
)

E = "shop/pricing.py::calculate_price"
OTHER = "shop/pricing.py::calculate_tax"
OK, BROKEN = FinalCheck(True, True), FinalCheck(True, False)


def notice(kind: StalenessKind, entity: str = E) -> NoticeDelivered:
    return NoticeDelivered(agent_id="a", call_id="c", kind=kind, entity_id=entity, new_version="v")


def rejected(reason: str) -> MergeRejected:
    return MergeRejected(submission_id="s", agent_id="a", reason=reason, details="")


def test_first_stage_is_the_earliest_signal_about_the_collision() -> None:
    conflict = MergeConflictDetected(submission_id="s", agent_id="a", files=[], entities=[E])
    cases: list[tuple[list[Event], bool, Stage]] = [
        ([notice(StalenessKind.PREDICTED), rejected("tests failed")], True, Stage.PREDICTED),
        ([ClaimRejected(agent_id="a", entity_id=E, holders=["b"])], True, Stage.PREDICTED),
        ([notice(StalenessKind.CONFIRMED)], True, Stage.DETECTED),
        ([notice(StalenessKind.PENDING, OTHER), conflict], True, Stage.CONFLICT),  # other entity
        ([rejected("tests failed"), notice(StalenessKind.PENDING)], True, Stage.TESTS),
        ([rejected("landing blocked")], True, Stage.CLEAN),
        ([], True, Stage.CLEAN),
        ([], False, Stage.ESCAPED),
    ]
    for events, final_ok, expected in cases:
        assert first_stage(events, {E}, final_ok) is expected, events


def test_counts_rework_broken_merges_stale_calls_and_cost() -> None:
    events: list[Event] = [
        ModelCallPerceived(agent_id="a", call_id="1", context={E: "v"}),
        ModelCallLogged(
            agent_id="a",
            call_id="1",
            log_path="",
            status_code=200,
            input_tokens=1000,
            output_tokens=10,
        ),
        ModelCallPerceived(agent_id="a", call_id="2", context={E: "v"}, stale=[E]),
        ModelCallLogged(
            agent_id="a",
            call_id="2",
            log_path="",
            status_code=200,
            input_tokens=3000,
            output_tokens=20,
        ),
        notice(StalenessKind.PENDING, OTHER),
        rejected("merge conflict"),
        rejected("tests failed"),
        MergeAccepted(
            submission_id="s", agent_id="a", commit="c", target_branch="main", tests_passed=False
        ),
        AgentExited(agent_id="b", returncode=1),
    ]
    m = compute_metrics(events, [E], BROKEN, price_model="claude-sonnet-5-5")
    # The stage comes from MergeConflictDetected (published before every conflict rejection).
    assert (m.first_stage, m.final_ok, m.acceptance_passed) == (Stage.TESTS, False, False)
    assert (m.rework, m.rejected_conflict, m.rejected_tests, m.broken_landed) == (2, 1, 1, 1)
    assert (m.stale_calls, m.stale_tokens, m.model_calls) == (1, 3020, 2)
    assert (m.notices_detected, m.notices_other) == (1, 1)
    assert m.est_cost_usd == (4000 * 2.0 + 30 * 10.0) / 1e6
    assert m.agents_failed == ["b"]
    assert compute_metrics([], [E], OK).first_stage is Stage.CLEAN
