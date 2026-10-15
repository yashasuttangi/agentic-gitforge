# 0007: How the staleness rules are evaluated

**Context.** DEVELOPMENT.md §6 defines *pending* and *confirmed* staleness. Implementing them
raises some questions: which version counts as "seen", what "changed on main" means for an
agent that edited the entity itself, and how dedup interacts with merges.

**Decision.**
- **Seen version** is the entity's version in the agent's *own* worktree when the call is
  made. Each agent has its own fingerprint index, kept current by its watcher.
- **Changes** are entities whose worktree version differs from the agent's base commit. Edits
  that revert an entity to its base version remove the change.
- **Pending**: another agent's current changed version differs from the seen version.
- **Confirmed**: the entity changed on the target branch *since this agent's base*, and the
  branch's version differs from the seen version. An agent's own edits never count as
  confirmed staleness.
- **Dedup key** is (agent, entity, new version). When a pending change is later merged to
  main, the version is the same, so the agent is not notified twice.
- The engine is the single source of truth. It is thread-safe and publishes typed events.
  The SQLite recorder and later the dashboard only consume those events.
- The target branch is polled every second rather than watched through `.git` internals.
  That is simple and robust to packed refs.

**Alternatives.** Using the base-commit version as the seen version (wrong once an agent
edits a file). Watching `.git/refs` directly (fragile with packed refs and worktrees).

**Consequences.** Detection depends on the watcher's debounce (0.2 s) and the branch poll
interval (1 s). A change made in the same instant as a call is caught on the next call.
`Forge.sync()` rescans everything at shutdown to catch missed file events.
