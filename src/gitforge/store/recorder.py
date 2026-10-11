"""Persists engine events from the bus into SQLite (the dashboard and eval read from here)."""

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    AgentExited,
    AgentStarted,
    EngineError,
    EntityChanged,
    Event,
    ModelCallLogged,
    ModelCallPerceived,
    NoticeDelivered,
    NoticeDropped,
    RunStarted,
    StalenessDetected,
)
from gitforge.store.db import Database


class Recorder:
    def __init__(self, db: Database, run_id: str) -> None:
        self.db = db
        self.run_id = run_id

    def attach(self, bus: EventBus) -> None:
        bus.subscribe_all(self.record)

    def record(self, event: Event) -> None:
        db, run = self.db, self.run_id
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
            case ModelCallPerceived():
                for entity_id, version in event.context.items():
                    db.execute(
                        "INSERT OR REPLACE INTO context_entities VALUES (?, ?, ?)",
                        (event.call_id, entity_id, version),
                    )
            case ModelCallLogged():
                db.execute(
                    "INSERT OR REPLACE INTO model_calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                    (event.call_id, run, event.agent_id, event.ts, event.log_path,
                     event.status_code, event.input_tokens, event.output_tokens),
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
                    " WHERE run_id = ? AND agent_id = ? AND entity_id = ? AND new_version IS ?"
                    " AND notified = 0 AND dropped_reason IS NULL",
                    (event.call_id, run, event.agent_id, event.entity_id, event.new_version),
                )
            case NoticeDropped():
                db.execute(
                    "UPDATE staleness_events SET dropped_reason = ?"
                    " WHERE run_id = ? AND agent_id = ? AND entity_id = ? AND new_version IS ?"
                    " AND notified = 0 AND dropped_reason IS NULL",
                    (event.reason, run, event.agent_id, event.entity_id, event.new_version),
                )
            case EngineError():
                db.execute(
                    "INSERT INTO engine_errors (run_id, source, message, ts) VALUES (?, ?, ?, ?)",
                    (run, event.source, event.message, event.ts),
                )
