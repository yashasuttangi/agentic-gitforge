"""Persists engine events from the bus into SQLite (the dashboard and eval read from here)."""

import json
from typing import Any

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    AgentExited,
    AgentIncomplete,
    AgentStarted,
    ClaimAcquired,
    ClaimReleased,
    CriterionReported,
    EngineError,
    EntityChanged,
    Event,
    MergeAccepted,
    MergeConflictDetected,
    MergeRejected,
    ModelCallLogged,
    ModelCallPerceived,
    NoticeDelivered,
    NoticeDropped,
    ResolverFinished,
    RunStarted,
    StalenessDetected,
    StalenessKind,
    TaskAssigned,
    VerificationFinished,
    WorkSubmitted,
)
from gitforge.events.serialize import event_payload, event_type
from gitforge.store.db import Database


def _is_predicted(kind: StalenessKind) -> int:
    """Rows match a delivered notice by its dedup key: a pending change that landed before
    delivery is delivered as confirmed but still settles the pending row."""
    return int(kind is StalenessKind.PREDICTED)


def runs(db: Database) -> list[dict[str, str]]:
    """Recorded runs, newest first."""
    rows = db.query("SELECT id, repo, target_branch, base_commit, ts FROM runs ORDER BY id DESC")
    keys = ("id", "repo", "target_branch", "base_commit", "ts")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def events_after(
    db: Database, run_id: str, after_id: int, limit: int = 500
) -> list[dict[str, Any]]:
    """Logged events of ``run_id`` with id > ``after_id``, oldest first."""
    rows = db.query(
        "SELECT id, type, ts, payload FROM events WHERE run_id = ? AND id > ? ORDER BY id LIMIT ?",
        (run_id, after_id, limit),
    )
    return [{"id": r[0], "type": r[1], "ts": r[2], "payload": json.loads(r[3])} for r in rows]


def active_claims(db: Database, run_id: str | None = None) -> list[tuple[str, str, str, str]]:
    """Unreleased claims as (run_id, entity_id, agent_id, ts), newest run first."""
    sql = "SELECT run_id, entity_id, agent_id, ts FROM claims WHERE released_ts IS NULL"
    params: tuple[str, ...] = ()
    if run_id is not None:
        sql += " AND run_id = ?"
        params = (run_id,)
    rows = db.query(sql + " ORDER BY run_id DESC, entity_id", params)
    return [(r[0], r[1], r[2], r[3]) for r in rows]


class Recorder:
    def __init__(self, db: Database, run_id: str) -> None:
        self.db = db
        self.run_id = run_id

    def attach(self, bus: EventBus) -> None:
        bus.subscribe_all(self.record)

    def record(self, event: Event) -> None:
        db, run = self.db, self.run_id
        db.execute(
            "INSERT INTO events (run_id, type, ts, payload) VALUES (?, ?, ?, ?)",
            (run, event_type(event), event.ts, json.dumps(event_payload(event))),
        )
        match event:
            case RunStarted():
                db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
                    (event.run_id, event.repo, event.target_branch, event.base_commit, event.ts),
                )
            case AgentStarted():
                db.execute(
                    "INSERT INTO agents VALUES (?, ?, ?, ?, ?, ?, 'running', NULL)",
                    (run, event.agent_id, event.role, event.worktree, event.branch,
                     event.base_commit),
                )  # fmt: skip
            case AgentExited():
                db.execute(
                    "UPDATE agents SET status = 'exited', returncode = ?"
                    " WHERE run_id = ? AND id = ?",
                    (event.returncode, run, event.agent_id),
                )
                db.execute(
                    "UPDATE tasks SET status = ? WHERE run_id = ? AND agent_id = ?",
                    ("done" if event.returncode == 0 else "failed", run, event.agent_id),
                )
            case AgentIncomplete():
                db.execute(
                    "UPDATE agents SET status = 'incomplete' WHERE run_id = ? AND id = ?",
                    (run, event.agent_id),
                )
            case ModelCallPerceived():
                for entity_id, version in event.context.items():
                    db.execute(
                        "INSERT OR REPLACE INTO context_entities VALUES (?, ?, ?)",
                        (event.call_id, entity_id, version),
                    )
            case ModelCallLogged():
                db.execute(
                    "INSERT OR REPLACE INTO model_calls (id, run_id, agent_id, ts, log_path,"
                    " status_code, tokens_in, tokens_out, cost, cache_write_tokens,"
                    " cache_read_tokens, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (event.call_id, run, event.agent_id, event.ts, event.log_path,
                     event.status_code, event.input_tokens, event.output_tokens, event.cost_usd,
                     event.cache_write_tokens, event.cache_read_tokens, event.model or None),
                )  # fmt: skip
            case EntityChanged():
                db.execute(
                    "INSERT INTO changes (run_id, agent_id, entity_id, old_version,"
                    " new_version, ts) VALUES (?, ?, ?, ?, ?, ?)",
                    (run, event.agent_id, event.entity_id, event.base_version, event.new_version,
                     event.ts),
                )  # fmt: skip
            case StalenessDetected():
                db.execute(
                    "INSERT INTO staleness_events (run_id, kind, agent_id, entity_id, seen_version,"
                    " new_version, cause_agent_id, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (run, event.kind, event.agent_id, event.entity_id, event.seen_version,
                     event.new_version, event.cause_agent_id, event.ts),
                )  # fmt: skip
            case NoticeDelivered():
                db.execute(
                    "UPDATE staleness_events SET notified = 1, notified_call_id = ?"
                    " WHERE run_id = ? AND (kind = 'predicted') = ? AND agent_id = ?"
                    " AND entity_id = ? AND new_version IS ? AND notified = 0"
                    " AND dropped_reason IS NULL",
                    (event.call_id, run, _is_predicted(event.kind), event.agent_id, event.entity_id,
                     event.new_version),
                )  # fmt: skip
            case NoticeDropped():
                db.execute(
                    "UPDATE staleness_events SET dropped_reason = ?"
                    " WHERE run_id = ? AND (kind = 'predicted') = ? AND agent_id = ?"
                    " AND entity_id = ? AND new_version IS ? AND notified = 0"
                    " AND dropped_reason IS NULL",
                    (event.reason, run, _is_predicted(event.kind), event.agent_id, event.entity_id,
                     event.new_version),
                )  # fmt: skip
            case ClaimAcquired():
                db.execute(
                    "INSERT INTO claims (run_id, agent_id, entity_id, ts) VALUES (?, ?, ?, ?)",
                    (run, event.agent_id, event.entity_id, event.ts),
                )
            case ClaimReleased():
                db.execute(
                    "UPDATE claims SET released_ts = ?"
                    " WHERE run_id = ? AND agent_id = ? AND entity_id = ? AND released_ts IS NULL",
                    (event.ts, run, event.agent_id, event.entity_id),
                )
            case WorkSubmitted():
                db.execute(
                    "INSERT INTO merges (id, run_id, agent_id, branch, head_commit, message,"
                    " status, ts) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)",
                    (event.submission_id, run, event.agent_id, event.branch, event.commit,
                     event.message, event.ts),
                )  # fmt: skip
            case MergeConflictDetected():
                db.execute(
                    "UPDATE merges SET conflict_entities = ? WHERE id = ?",
                    (",".join(event.entities), event.submission_id),
                )
            case ResolverFinished():
                db.execute(
                    "UPDATE merges SET resolved_by_resolver = ? WHERE id = ?",
                    (int(event.resolved), event.submission_id),
                )
            case VerificationFinished():
                db.execute(
                    "UPDATE merges SET test_passed = ? WHERE id = ?",
                    (int(event.passed), event.submission_id),
                )
            case MergeAccepted():
                db.execute(
                    "UPDATE merges SET status = 'accepted', merged_commit = ?, finished_ts = ?"
                    " WHERE id = ?",
                    (event.commit, event.ts, event.submission_id),
                )
            case MergeRejected():
                db.execute(
                    "UPDATE merges SET status = 'rejected', reason = ?, details = ?,"
                    " finished_ts = ? WHERE id = ?",
                    (event.reason, event.details, event.ts, event.submission_id),
                )
            case EngineError():
                db.execute(
                    "INSERT INTO engine_errors (run_id, source, message, ts) VALUES (?, ?, ?, ?)",
                    (run, event.source, event.message, event.ts),
                )
            case TaskAssigned():
                db.execute(
                    "INSERT OR REPLACE INTO tasks VALUES (?, ?, ?, ?, ?, ?, 'assigned', ?)",
                    (run, event.issue_id, event.task_id, event.agent_id, event.role,
                     event.intent, event.ts),
                )  # fmt: skip
            case CriterionReported():
                db.execute(
                    "INSERT OR REPLACE INTO criteria_results VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run, event.issue_id, event.criterion_id, event.agent_id, event.verdict,
                     event.evidence, event.ts),
                )  # fmt: skip
