# 0009: Merge queue: submit over MCP, merge in an integration worktree, land carefully

**Context.** Phase 4 merges agent branches one at a time, runs the target repo's tests, and
sends failures back to the agent. Headless agents (`claude -p`) exit when their task is done,
so failures have to reach them while they are still running. The user's checkout of the
target branch must never be left in a surprising state.

**Decision.**
- **Submitting.** Agents call the `submit_work(message)` MCP tool. GitForge commits the
  agent's worktree (as `<agent> <agent@gitforge.invalid>`, never including `__pycache__`,
  `.pytest_cache` and similar), queues it, and the tool call **waits** for the outcome:
  `ACCEPTED`, `REJECTED` with the test output or a conflict report, `NOT LANDED`, or
  `Nothing to submit`. A rejected agent fixes the problem and calls the tool again, which
  re-queues it. The runner sets `MCP_TOOL_TIMEOUT` (30 min) so Claude Code waits for long test
  runs. Work left unsubmitted when an agent exits is queued once automatically, and its
  outcome is recorded.
- **Merging.** A single worker merges each submission into the current target tip, inside a
  detached integration worktree (`.gitforge/worktrees/<run>/_integration`). The user's
  checkout is not used. `WeaveMergeEngine` requires `gitforge init` (Weave as the driver for
  Python files). `GitMergeEngine` uses plain git and is the fallback.
- **Conflicts.** Same-entity conflicts are read from git's merge stages (base, target,
  incoming). With a resolver configured, it runs in the integration worktree and gets both
  intents (the tasks of the agents behind each side) and both entity diffs. Leftover markers
  mean the resolution failed. Without a resolver, or when it fails, the submission is
  rejected. The target branch is then merged into the agent's worktree, so the agent sees the
  markers in its own files, resolves them, and resubmits.
- **Verifying.** The test command from the run file (`merge.verify`, default
  `python -m pytest -q`) runs on the merge result. A non-zero exit or a timeout rejects the
  submission, and the last 60 lines of output go back to the agent.
- **Landing.** If the target branch is checked out (usually the user's main checkout), that
  checkout is fast-forwarded, but only when it has no uncommitted changes to tracked files.
  Otherwise the merge is reported as `NOT LANDED`. If the branch is not checked out, the ref is
  updated with compare-and-swap. If the branch moved during verification, the merge is redone
  (up to three attempts). After landing, the branch monitor is polled at once, so other agents
  get *confirmed* notices on their next call.
- **Notices at delivery.** A queued *pending* notice whose change has landed by delivery time
  is delivered as *confirmed* (same dedup key, so still delivered once).

**Alternatives.** Queue on agent exit and relaunch the agent with the failure (needs session
resumption, and the agent loses its in-flight context). An asynchronous result delivered as a
notice (agents that have already finished never see it). Landing on a separate integration
branch (safer, but confirmed staleness would then track a branch nobody works on).

**Consequences.** An agent's intermediate commits (including rejected attempts) reach the
target branch through the merge commit. Squashing is a possible option later. Submissions from
one agent are serialized, and agents wait on each other only through the single queue.
