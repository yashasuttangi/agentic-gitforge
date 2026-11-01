from hypothesis import given, settings
from hypothesis import strategies as st

from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import NoticeDropped, StalenessDetected, StalenessKind
from gitforge.staleness.engine import NoticeKey, StalenessEngine

E = "shop/pricing.py::calculate_price"


def make_engine(*agents: str) -> tuple[StalenessEngine, EventCollector]:
    bus = EventBus()
    collector = EventCollector(bus)
    engine = StalenessEngine(bus)
    for agent in agents:
        engine.add_agent(agent)
    return engine, collector


def test_pending_when_other_agent_changes_seen_entity() -> None:
    engine, events = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")

    [notice] = engine.take_notices("A", "call-2")
    assert (notice.kind, notice.new_version, notice.cause_agent_id) == (
        StalenessKind.PENDING, "v2", "B",
    )  # fmt: skip
    assert len(events.of(StalenessDetected)) == 1
    assert engine.take_notices("A") == []  # delivered once


def test_change_before_read_is_caught_on_read() -> None:
    engine, _ = make_engine("A", "B")
    engine.record_change("B", E, "v1", "v2")
    engine.update_context("A", {E: "v1"})
    assert [n.new_version for n in engine.take_notices("A")] == ["v2"]


def test_no_notice_for_own_changes_or_unseen_entities() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("A", E, "v1", "v2")
    engine.record_change("B", "other::f", "x1", "x2")
    assert engine.take_notices("A") == []
    assert engine.take_notices("B") == []


def test_deduplicates_per_agent_entity_version() -> None:
    engine, _ = make_engine("A", "B", "C")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")
    assert len(engine.take_notices("A")) == 1
    engine.update_context("A", {E: "v1"})  # read again: same new version, no repeat
    engine.record_change("C", E, "v1", "v2")  # same content from another agent
    assert engine.take_notices("A") == []
    engine.record_change("B", E, "v1", "v3")  # a newer version is news
    assert [n.new_version for n in engine.take_notices("A")] == ["v3"]


def test_queued_notice_dropped_when_cause_reverted() -> None:
    engine, events = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")
    engine.record_change("B", E, "v1", "v1")  # reverted before A's next call
    assert engine.take_notices("A") == []
    assert events.of(NoticeDropped)[0].reason == "cause no longer holds"


def test_queued_notice_dropped_when_entity_leaves_context() -> None:
    engine, events = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")
    engine.update_context("A", {})
    assert engine.take_notices("A") == []
    assert events.of(NoticeDropped)[0].reason == "entity left the agent's context"


def test_confirmed_when_target_branch_changes() -> None:
    engine, _ = make_engine("A")
    engine.update_context("A", {E: "v1"})
    engine.record_main_change(E, "v1", "v2")
    [notice] = engine.take_notices("A")
    assert (notice.kind, notice.cause_agent_id) == (StalenessKind.CONFIRMED, None)


def test_confirmed_ignores_agents_own_edit_when_main_is_unchanged() -> None:
    engine, _ = make_engine("A")
    engine.record_change("A", E, "v1", "mine")
    engine.update_context("A", {E: "mine"})
    assert engine.take_notices("A") == []


def test_main_change_reverted_on_main_clears_cause() -> None:
    engine, _ = make_engine("A")
    engine.update_context("A", {E: "v1"})
    engine.record_main_change(E, "v1", "v2")
    engine.record_main_change(E, "v2", "v1")
    assert engine.take_notices("A") == []


def test_merge_of_pending_change_is_not_notified_twice() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")
    assert len(engine.take_notices("A")) == 1
    engine.record_main_change(E, "v1", "v2")  # B's change lands on main
    assert engine.take_notices("A") == []


def test_deleted_entity() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", None)
    assert [n.new_version for n in engine.take_notices("A")] == [None]


# --- property test: random interleavings (DEVELOPMENT.md §10) ------------------

AGENTS = ["A", "B", "C"]
ENTITIES = ["e1", "e2"]
VERSIONS = ["v0", "v1", "v2"]  # v0 is the base version everywhere

ops = st.lists(
    st.one_of(
        st.tuples(st.just("read"), st.sampled_from(AGENTS), st.sets(st.sampled_from(ENTITIES))),
        st.tuples(st.just("write"), st.sampled_from(AGENTS), st.sampled_from(ENTITIES),
                  st.sampled_from(VERSIONS)),
        st.tuples(st.just("main"), st.sampled_from(ENTITIES), st.sampled_from(VERSIONS)),
    ),
    max_size=40,
)  # fmt: skip


@settings(max_examples=300)
@given(ops)
def test_no_stale_dependency_missed_and_no_duplicate_notice(operations: list[tuple]) -> None:  # type: ignore[type-arg]
    engine, _ = make_engine(*AGENTS)
    worktree = {a: dict.fromkeys(ENTITIES, "v0") for a in AGENTS}
    main = dict.fromkeys(ENTITIES, "v0")
    context: dict[str, dict[str, str]] = {a: {} for a in AGENTS}
    delivered: list[NoticeKey] = []

    for op in operations:
        if op[0] == "read":
            _, agent, entities = op
            context[agent] = {e: worktree[agent][e] for e in entities}
            engine.update_context(agent, context[agent])
            delivered += [n.key for n in engine.take_notices(agent)]

            # Oracle: every stale cause that holds right now has been delivered at some point.
            for e, seen in context[agent].items():
                expected: set[str | None] = {
                    worktree[b][e] for b in AGENTS
                    if b != agent and worktree[b][e] != "v0" and worktree[b][e] != seen
                }  # fmt: skip
                if main[e] != "v0" and main[e] != seen:
                    expected.add(main[e])
                for new in expected:
                    assert (agent, e, new) in delivered
        elif op[0] == "write":
            _, agent, e, version = op
            worktree[agent][e] = version
            engine.record_change(agent, e, "v0", version)
        else:
            _, e, version = op
            engine.record_main_change(e, main[e], version)
            main[e] = version

    assert len(delivered) == len(set(delivered)), "a notice was delivered twice"


# --- predicted (claims) -----------------------------------------------------------


def test_predicted_when_other_agent_claims_seen_entity() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_claim("B", E)
    [notice] = engine.take_notices("A")
    assert (notice.kind, notice.cause_agent_id, notice.new_version) == (
        StalenessKind.PREDICTED, "B", None,
    )  # fmt: skip
    assert engine.take_notices("B") == []  # the claimer is not warned about itself


def test_claim_before_read_is_predicted_on_read() -> None:
    engine, _ = make_engine("A", "B")
    engine.record_claim("B", E)
    engine.update_context("A", {E: "v1"})
    assert [n.kind for n in engine.take_notices("A")] == [StalenessKind.PREDICTED]


def test_predicted_then_pending_are_separate_notices() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_claim("B", E)
    assert [n.kind for n in engine.take_notices("A")] == [StalenessKind.PREDICTED]
    engine.record_change("B", E, "v1", "v2")  # the write the warning predicted
    assert [n.kind for n in engine.take_notices("A")] == [StalenessKind.PENDING]
    engine.update_context("A", {E: "v1"})
    assert engine.take_notices("A") == []  # neither repeats


def test_predicted_dropped_when_claim_released_before_delivery() -> None:
    engine, events = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_claim("B", E)
    engine.record_release("B", E)
    assert engine.take_notices("A") == []
    assert events.of(NoticeDropped)[0].reason == "cause no longer holds"


def test_agents_seeing() -> None:
    engine, _ = make_engine("A", "B", "C")
    engine.update_context("A", {E: "v1"})
    engine.update_context("C", {E: "v1", "other": "x"})
    assert engine.agents_seeing(E) == ["A", "C"]


claim_ops = st.lists(
    st.one_of(
        st.tuples(st.just("read"), st.sampled_from(AGENTS), st.sets(st.sampled_from(ENTITIES))),
        st.tuples(st.just("claim"), st.sampled_from(AGENTS), st.sampled_from(ENTITIES)),
        st.tuples(st.just("release"), st.sampled_from(AGENTS), st.sampled_from(ENTITIES)),
    ),
    max_size=40,
)


@settings(max_examples=300)
@given(claim_ops)
def test_no_claim_overlap_missed_and_no_duplicate_warning(operations: list[tuple]) -> None:  # type: ignore[type-arg]
    engine, _ = make_engine(*AGENTS)
    claims: dict[str, set[str]] = {e: set() for e in ENTITIES}
    delivered: list[NoticeKey] = []
    for op in operations:
        kind, agent, target = op
        if kind == "claim":
            claims[target].add(agent)
            engine.record_claim(agent, target)
        elif kind == "release":
            claims[target].discard(agent)
            engine.record_release(agent, target)
        else:
            engine.update_context(agent, dict.fromkeys(target, "v0"))
            delivered += [n.key for n in engine.take_notices(agent)]
            for e in target:
                for holder in claims[e] - {agent}:
                    assert (agent, e, f"claimed-by:{holder}") in delivered
    assert len(delivered) == len(set(delivered))


def test_pending_that_lands_before_delivery_is_reported_as_confirmed() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_change("B", E, "v1", "v2")
    engine.record_main_change(E, "v1", "v2")  # B's change merged before A's next call
    [notice] = engine.take_notices("A")
    assert (notice.kind, notice.cause_agent_id) == (StalenessKind.CONFIRMED, None)


def test_own_landed_change_is_not_confirmed_staleness() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})  # A read e, then edited it
    engine.update_context("B", {E: "v1"})
    engine.record_change("A", E, "v1", "v2")
    engine.record_main_change(E, "v1", "v2")  # A's change landed
    assert engine.take_notices("A") == []
    assert [n.kind for n in engine.take_notices("B")] == [StalenessKind.CONFIRMED]


def test_deletion_on_main_is_confirmed_for_untouched_entity() -> None:
    engine, _ = make_engine("A")
    engine.update_context("A", {E: "v1"})
    engine.record_main_change(E, "v1", None)
    assert [(n.kind, n.new_version) for n in engine.take_notices("A")] == [
        (StalenessKind.CONFIRMED, None)
    ]


def test_uninformed_stale_until_the_notice_is_delivered() -> None:
    engine, _ = make_engine("A", "B")
    engine.update_context("A", {E: "v1"})
    engine.record_claim("B", E)
    assert engine.uninformed_stale("A") == []  # a claim alone is not stale code
    engine.record_change("B", E, "v1", "v2")
    assert engine.uninformed_stale("A") == [E]
    engine.take_notices("A")
    assert engine.uninformed_stale("A") == []
    engine.record_change("B", E, "v1", "v3")  # changed again: stale again until told
    assert engine.uninformed_stale("A") == [E]
