from pathlib import Path

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    AgentStarted,
    EntityChanged,
    ModelCallLogged,
    ModelCallPerceived,
    NoticeDelivered,
    NoticeDropped,
    RunStarted,
    StalenessDetected,
    StalenessKind,
)
from gitforge.store.db import Database
from gitforge.store.models import MIGRATIONS
from gitforge.store.recorder import Recorder


def _setup() -> tuple[Database, EventBus]:
    db = Database(":memory:")
    bus = EventBus()
    Recorder(db, "r1").attach(bus)
    bus.publish(RunStarted(run_id="r1", repo="/repo", target_branch="main", base_commit="c0"))
    return db, bus


def _stale(bus: EventBus, new: str) -> None:
    bus.publish(
        StalenessDetected(
            kind=StalenessKind.PENDING, agent_id="A", entity_id="e", seen_version="v1",
            new_version=new, cause_agent_id="B",
        )
    )  # fmt: skip


def test_migrations_applied() -> None:
    assert Database(":memory:").schema_version == len(MIGRATIONS)


def test_records_run_agents_calls_and_changes() -> None:
    db, bus = _setup()
    bus.publish(
        AgentStarted(run_id="r1", agent_id="A", role="dev", worktree="/w", branch="b",
                     base_commit="c0")
    )  # fmt: skip
    bus.publish(ModelCallPerceived(agent_id="A", call_id="c1", context={"e": "v1", "f": "v9"}))
    bus.publish(
        ModelCallLogged(agent_id="A", call_id="c1", log_path="/l.jsonl", status_code=200,
                        input_tokens=10, output_tokens=2, cache_write_tokens=3,
                        cache_read_tokens=4, model="claude-haiku-5-5", cost_usd=0.5)
    )  # fmt: skip
    bus.publish(EntityChanged(agent_id="A", entity_id="e", base_version="v1", new_version="v2"))

    assert db.query("SELECT status FROM agents")[0][0] == "running"
    row = db.query("SELECT tokens_in, tokens_out, cache_write_tokens, cache_read_tokens, model,"
                   " cost FROM model_calls")[0]  # fmt: skip
    assert tuple(row) == (10, 2, 3, 4, "claude-haiku-5-5", 0.5)
    assert db.query("SELECT COUNT(*) FROM context_entities WHERE call_id = 'c1'")[0][0] == 2
    assert db.query("SELECT new_version FROM changes")[0][0] == "v2"


def test_staleness_delivery_and_drop() -> None:
    db, bus = _setup()
    _stale(bus, "v2")
    _stale(bus, "v3")
    bus.publish(
        NoticeDelivered(agent_id="A", call_id="c2", kind=StalenessKind.PENDING, entity_id="e",
                        new_version="v2")
    )  # fmt: skip
    bus.publish(
        NoticeDropped(agent_id="A", kind=StalenessKind.PENDING, entity_id="e", new_version="v3",
                      reason="cause no longer holds")
    )  # fmt: skip
    rows = db.query(
        "SELECT new_version, notified, notified_call_id, dropped_reason FROM staleness_events"
        " ORDER BY id"
    )
    assert [tuple(r) for r in rows] == [
        ("v2", 1, "c2", None),
        ("v3", 0, None, "cause no longer holds"),
    ]


def test_claims_recorded_and_released() -> None:
    from gitforge.events.models import ClaimAcquired, ClaimReleased
    from gitforge.store.recorder import active_claims

    db, bus = _setup()
    bus.publish(ClaimAcquired(agent_id="A", entity_id="e1"))
    bus.publish(ClaimAcquired(agent_id="B", entity_id="e2"))
    bus.publish(ClaimReleased(agent_id="A", entity_id="e1"))
    assert [(r[1], r[2]) for r in active_claims(db)] == [("e2", "B")]
    assert active_claims(db, run_id="other") == []


def test_merges_recorded() -> None:
    from gitforge.events.models import (
        MergeAccepted,
        MergeConflictDetected,
        MergeRejected,
        ResolverFinished,
        VerificationFinished,
        WorkSubmitted,
    )

    db, bus = _setup()
    for sid in ("s1", "s2"):
        bus.publish(WorkSubmitted(submission_id=sid, agent_id="A", branch="b", commit="c",
                                  message="m"))  # fmt: skip
    bus.publish(MergeConflictDetected(submission_id="s1", agent_id="A", files=["f.py"],
                                      entities=["f.py::x", "f.py::y"]))  # fmt: skip
    bus.publish(ResolverFinished(submission_id="s1", resolved=True))
    bus.publish(VerificationFinished(submission_id="s1", agent_id="A", passed=True, returncode=0,
                                     duration_ms=5))  # fmt: skip
    bus.publish(MergeAccepted(submission_id="s1", agent_id="A", commit="m1", target_branch="main"))
    bus.publish(MergeRejected(submission_id="s2", agent_id="A", reason="tests failed",
                              details="1 failed"))  # fmt: skip
    rows = db.query(
        "SELECT id, status, merged_commit, conflict_entities, resolved_by_resolver, test_passed,"
        " reason FROM merges ORDER BY id"
    )
    assert [tuple(r) for r in rows] == [
        ("s1", "accepted", "m1", "f.py::x,f.py::y", 1, 1, None),
        ("s2", "rejected", None, None, None, None, "tests failed"),
    ]


def test_pending_row_settled_when_delivered_as_confirmed() -> None:
    db, bus = _setup()
    _stale(bus, "v2")  # recorded as pending
    bus.publish(
        NoticeDelivered(agent_id="A", call_id="c9", kind=StalenessKind.CONFIRMED, entity_id="e",
                        new_version="v2")
    )  # fmt: skip
    assert tuple(db.query("SELECT kind, notified, notified_call_id FROM staleness_events")[0]) == (
        "pending", 1, "c9",
    )  # fmt: skip


def test_event_log_and_readers(tmp_path: Path) -> None:
    from gitforge.events.models import ClaimAcquired
    from gitforge.store.recorder import events_after, runs

    path = tmp_path / "gitforge.db"
    db = Database(path)
    bus = EventBus()
    Recorder(db, "r1").attach(bus)
    bus.publish(RunStarted(run_id="r1", repo="/repo", target_branch="main", base_commit="c0"))
    bus.publish(ClaimAcquired(agent_id="A", entity_id="e"))

    reader = Database(path, readonly=True)
    assert [r["id"] for r in runs(reader)] == ["r1"]
    first, second = events_after(reader, "r1", 0)
    assert (first["type"], second["type"]) == ("RunStarted", "ClaimAcquired")
    assert second["payload"] == {"agent_id": "A", "entity_id": "e"}
    assert events_after(reader, "r1", second["id"]) == []
    assert events_after(reader, "other", 0) == []


def test_issue_tasks_and_verdicts_recorded() -> None:
    from gitforge.events.models import AgentExited, CriterionReported, TaskAssigned

    db, bus = _setup()
    bus.publish(TaskAssigned(issue_id="gh-1", task_id="T1", agent_id="dev-t1", role="dev",
                             intent="Add shipping"))  # fmt: skip
    bus.publish(TaskAssigned(issue_id="gh-1", task_id="T2", agent_id="dev-t2", role="dev",
                             intent="Format prices"))  # fmt: skip
    bus.publish(AgentExited(agent_id="dev-t1", returncode=0))
    bus.publish(AgentExited(agent_id="dev-t2", returncode=1))
    bus.publish(CriterionReported(issue_id="gh-1", criterion_id="AC1", agent_id="qa",
                                  verdict="pass", evidence="ran tests"))  # fmt: skip
    rows = db.query("SELECT task_id, agent_id, status FROM tasks ORDER BY task_id")
    assert [tuple(r) for r in rows] == [("T1", "dev-t1", "done"), ("T2", "dev-t2", "failed")]
    [verdict] = db.query("SELECT criterion_id, verdict, evidence FROM criteria_results")
    assert tuple(verdict) == ("AC1", "pass", "ran tests")
