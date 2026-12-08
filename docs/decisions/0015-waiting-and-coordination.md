# 0015: Blocked agents wait for claims; a coordinator decides what waiting cannot

**Context.** The first run with a real model (two Claude Code agents, `claude-haiku-5-5`,
both changing `calculate_price`) showed that a rejected claim was a dead end. dev-2 claimed
the function, changed it and landed its change. dev-1's claim was refused, and its
instructions said "coordinate or choose a different change". But it runs unattended
(`claude -p`) and had no way to coordinate, so it asked a question nobody could answer and
exited without doing its task. dev-2 released the claim three seconds later. The run also
recorded dev-1 as "exited", exactly like dev-2, so nothing said its task was never done.

**Decision.** Two layers, from cheap and deterministic to model-driven.

- **Layer 1: waiting (no model calls).**
  - `wait_for_release(file_path, entity_name)` queues the agent for a held entity and
    blocks. Waiters are served in arrival order, and nobody can claim past the queue.
  - A released claim passes straight to the next waiter. If the holder changed the entity
    and that change has not landed, the hand-over waits until it lands: the holder keeps the
    claim (`ClaimReleaseDeferred`), and the merge queue's landing hook settles it. The next
    agent then builds on the landed version, not on the one it started from.
  - On hand-over, GitForge merges the target branch into the waiter's worktree. It saves
    the waiter's work in progress first, and leaves conflict markers for the agent. The tool
    returns `GRANTED` with a diff of how the entity changed while it waited.
  - A wait that would close a cycle (each agent waits for an entity the next one holds) is
    refused at once as `DEADLOCK`. A wait longer than `coordination.wait_timeout` (default
    300 s) returns `TIMED OUT`. Both say what to do instead. Exits and the end of the run
    cancel waits.
  - Agents are told that they run unattended and must never stop to ask for input.
  - After the merge queue drains, an agent whose role submits work but landed none is
    flagged `incomplete` (`AgentIncomplete`, with the reason), in the database, the run
    summary and the dashboard.
- **Layer 2: a coordinator agent (optional, `coordination.coordinator`).**
  - Three things go to the coordinator: a deadlock, a timed-out wait, and an agent's own
    `request_coordination(reason, [entity])`, e.g. when its task contradicts another
    agent's.
  - GitForge groups each new request with every pending request that shares an agent with
    it (transitively) into a *case*. Cases run one at a time.
  - The coordinator runs in its own worktree, reset to the target branch. It sees each
    involved agent's task, claims, wait and workspace diff, plus what has landed (saved as
    `runs/<run>/case-N.md`). It calls `resolve_case` once with a summary, an instruction
    per agent, claims to take away (`release`) and who gets an entity next (`grant`).
  - GitForge validates the decision and applies the claim changes itself. The blocked
    requesters get their instruction as the tool result. Every other agent gets it injected
    into its next model call (`<gitforge-coordinator>`), like a staleness notice.
  - If the coordinator exits without deciding, each requester gets deterministic fallback
    advice.
  - The built-in `coordinator` role has only `list_claims` and `resolve_case`.

**Alternatives.**
- *A tree of orchestrators.* An agent that hits an overlap becomes the orchestrator of the
  agents involved, recursively. We rejected this as the mechanism for overlaps found during
  a run, for four reasons:
  - Overlaps form a graph, not a tree. An overlap across two subtrees has no natural owner,
    and resolving it pushes decisions up toward a root that manages everything.
  - Promoting a worker mid-task mixes its half-done work with management.
  - Cycles across levels deadlock, and no LLM in the tree is placed to notice them.
  - Every level adds model calls and loses detail in reports, while GitForge already holds
    the exact facts (claims, waits, context, diffs) for free.

  Hierarchy does fit planning, before work starts: the planner splits issues into tasks.
- *Let agents message each other.* This leaves the decision to whichever agent reads its
  messages first, with no one accountable for the outcome.
- *Fail fast on a refused claim.* This is what happened in the real run.

**Consequences.**
- Most overlaps cost nothing: an agent waits a few seconds and continues on the landed code.
- A deferred hand-over can make a waiter wait until the holder's merge lands. The timeout
  bounds this, and the coordinator covers holders that never land.
- Taking a claim away does not undo the former holder's edits. The coordinator has to tell
  it what to do with them, and an ignored instruction surfaces as a merge conflict.
- Real models following these instructions is not measured yet. The `claim-wait` and
  `deadlock-coordinator` scenarios exercise both layers end to end with scripted agents
  at $0.
