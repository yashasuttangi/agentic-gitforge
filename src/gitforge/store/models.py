"""Table definitions as ordered migrations. Append new migrations; never edit old ones.

Differences from the DEVELOPMENT.md §6 sketch (docs/decisions/0006-runs-and-worktrees.md):
rows carry a ``run_id`` because agent ids repeat across runs, and ``model_calls`` points at
its JSONL ``log_path`` (request and response live in the same record). Tables for later
phases arrive with their own migrations (5: tasks and criteria results, phase 7).
"""

MIGRATIONS: list[str] = [
    # 1: phase 2, runs, agents, model calls, context sets, changes, staleness
    """
    CREATE TABLE runs (
        id TEXT PRIMARY KEY,
        repo TEXT NOT NULL,
        target_branch TEXT NOT NULL,
        base_commit TEXT NOT NULL,
        ts TEXT NOT NULL
    );
    CREATE TABLE agents (
        run_id TEXT NOT NULL REFERENCES runs(id),
        id TEXT NOT NULL,
        role TEXT NOT NULL,
        worktree_path TEXT NOT NULL,
        branch TEXT NOT NULL,
        base_commit TEXT NOT NULL,
        status TEXT NOT NULL,
        returncode INTEGER,
        PRIMARY KEY (run_id, id)
    );
    CREATE TABLE model_calls (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        ts TEXT NOT NULL,
        log_path TEXT NOT NULL,
        status_code INTEGER NOT NULL,
        tokens_in INTEGER NOT NULL,
        tokens_out INTEGER NOT NULL,
        cost REAL
    );
    CREATE TABLE context_entities (
        call_id TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        version TEXT NOT NULL,
        PRIMARY KEY (call_id, entity_id)
    );
    CREATE TABLE changes (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        old_version TEXT,
        new_version TEXT,
        ts TEXT NOT NULL
    );
    CREATE TABLE staleness_events (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        seen_version TEXT NOT NULL,
        new_version TEXT,
        cause_agent_id TEXT,
        ts TEXT NOT NULL,
        notified INTEGER NOT NULL DEFAULT 0,
        notified_call_id TEXT,
        dropped_reason TEXT
    );
    CREATE TABLE engine_errors (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        source TEXT NOT NULL,
        message TEXT NOT NULL,
        ts TEXT NOT NULL
    );
    CREATE INDEX idx_staleness_agent ON staleness_events (run_id, agent_id, entity_id);
    """,
    # 2: phase 3, claims
    """
    CREATE TABLE claims (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        ts TEXT NOT NULL,
        released_ts TEXT
    );
    CREATE INDEX idx_claims_active ON claims (run_id, entity_id, released_ts);
    """,
    # 3: phase 4, merge queue
    """
    CREATE TABLE merges (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        branch TEXT NOT NULL,
        head_commit TEXT NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL,
        reason TEXT,
        merged_commit TEXT,
        conflict_entities TEXT,
        resolved_by_resolver INTEGER,
        test_passed INTEGER,
        details TEXT,
        ts TEXT NOT NULL,
        finished_ts TEXT
    );
    """,
    # 4: phase 5, full event log (the dashboard replays and follows runs from it)
    """
    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        type TEXT NOT NULL,
        ts TEXT NOT NULL,
        payload TEXT NOT NULL
    );
    CREATE INDEX idx_events_run ON events (run_id, id);
    """,
    # 5: phase 7, issue work: the task each agent was given, and QA verdicts per criterion
    """
    CREATE TABLE tasks (
        run_id TEXT NOT NULL,
        issue_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        role TEXT NOT NULL,
        intent_text TEXT NOT NULL,
        status TEXT NOT NULL,
        ts TEXT NOT NULL,
        PRIMARY KEY (run_id, task_id)
    );
    CREATE TABLE criteria_results (
        run_id TEXT NOT NULL,
        issue_id TEXT NOT NULL,
        criterion_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        verdict TEXT NOT NULL,
        evidence TEXT NOT NULL,
        ts TEXT NOT NULL,
        PRIMARY KEY (run_id, criterion_id)
    );
    """,
    # 6: token usage and cost per call (``tokens_in`` stays the uncached part of the prompt)
    """
    ALTER TABLE model_calls ADD COLUMN cache_write_tokens INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE model_calls ADD COLUMN cache_read_tokens INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE model_calls ADD COLUMN model TEXT;
    """,
]
