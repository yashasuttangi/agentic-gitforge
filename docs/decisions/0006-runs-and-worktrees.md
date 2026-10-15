# 0006: Runs, worktree layout, and run-scoped storage

**Context.** Phase 2 runs several agents, each in its own git worktree. Agent ids such as
`dev-1` repeat from run to run, and nothing in the target repo should change.

**Decision.**
- Every `gitforge run` gets a run id (UTC timestamp). Each agent works on branch
  `gitforge/<run_id>/<agent_id>` in worktree `<repo>/.gitforge/worktrees/<run_id>/<agent_id>`.
- `/.gitforge/` is added to `.git/info/exclude` (local only), so the repo's tracked files and
  `git status` are unchanged.
- Worktrees and branches are kept after a run, because the branches hold the agents' work and
  phase 4 merges them. `gitforge clean` removes worktrees and keeps branches.
- The SQLite database lives at `<repo>/.gitforge/gitforge.db`, one per project. Rows carry
  `run_id`, which differs from the §6 sketch. `model_calls` stores `log_path` instead of
  separate request and response paths, since one JSONL record holds both.
- Call logs go to `.gitforge/logs/<agent_id>/<run_id>.jsonl`. Agent stdout and stderr go to
  `.gitforge/runs/<run_id>/<agent_id>.log`.
- Schema changes are append-only migrations tracked with `PRAGMA user_version`.

**Alternatives.** Worktrees next to the repo (scatters state outside the project); one
database per run (makes cross-run evaluation harder); fixed branch names per agent (they
collide across runs).

**Consequences.** Old runs pile up branches. A cleanup policy can come with the forge
shell (phase 7).
