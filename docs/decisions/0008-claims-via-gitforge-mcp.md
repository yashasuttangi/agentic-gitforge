# 0008: Agents claim entities through GitForge's MCP endpoint, stored by Weave

**Context.** Phase 3 needs agents to declare which entities they will change, so GitForge can
warn other agents (*predicted* staleness) before the write happens. The plan had agents talk
to `weave-mcp` directly. Checking Weave 0.7.1 (Homebrew, MIT OR Apache-2.0) turned up:

- Claim tools are experimental: they need `WEAVE_EXPERIMENTAL=1`, and their result formats
  are undocumented.
- Claims are stored in `.weave/state.automerge` in the working tree. Weave finds the repo from
  each call's file path, so agents in separate worktrees would each keep their own claims.
- CLI (`weave experimental claim|release|status`): a rejected claim prints
  `✗ … already claimed by '<agent>'` and still **exits 0**. Unknown entities exit 1.
- Entities are claimed by **short name** (`add_item`, not `Cart.add_item`), with no parent
  selector.
- `release` by a non-owner prints success but **leaves the claim in place**.
- `status` needs `--file` (or `--agent`, which only knows agents registered over MCP) and
  prints human-readable lines such as ``• function `calculate_price` v0 [claimed by dev-1]``.
- `weave setup --local` writes `.git/info/attributes` and `merge.weave.*` in the local git
  config. Tracked files are untouched.

**Decision.**
- Agents claim through a small MCP endpoint served by GitForge's proxy at
  `/agents/<agent_id>/mcp` (Streamable HTTP, JSON responses). As with the model proxy, the URL
  identifies the agent (ADR 0002). Tools: `claim_entity`, `release_entity`, `list_claims`.
- Claims go through the `Coordinator` protocol (DEVELOPMENT.md §7). `WeaveCoordinator` runs the
  Weave CLI in the **main repo**, so every agent shares one claim store. It parses the output,
  checks ownership before releasing, and maps GitForge ids (`file::Qual.name`) to Weave's
  short names. `InMemoryCoordinator` is the fake for tests and machines without Weave.
- Each accepted claim and release becomes an event. The staleness engine raises *predicted*
  notices for other agents that have the entity in context. A run releases an agent's claims
  when the agent exits.
- `gitforge init` runs `weave setup --local` and checks the pinned version (0.7.1).
- The Claude Code preset gets the endpoint through `--mcp-config` (with `--strict-mcp-config`,
  so the user's personal MCP servers stay out of agent runs) and a short instruction to claim
  before editing.

**Alternatives.** Agents use `weave-mcp` directly and GitForge polls each worktree's Weave state
(slow, claims split per worktree, depends on experimental output formats in many places).
Reading `.weave/state.automerge` directly (an Automerge binary format, which is fragile).

**Consequences.** Weave stays the store of record, and the merge driver is reused in phase 4.
Two methods with the same short name in one file share a Weave claim. GitForge still tells
them apart in its own events and database. If Weave stabilizes its claim API, only
`WeaveCoordinator` has to change.
