# Architecture decision records

One short file per non-obvious decision: **Context, Decision, Alternatives, Consequences.**
Number sequentially (`NNNN-short-title.md`). Supersede rather than rewrite old records.

| # | Decision |
| --- | --- |
| [0001](0001-anthropic-messages-first.md) | Anthropic Messages is the first proxy API format |
| [0002](0002-agent-identity-via-url.md) | Agents are identified by a URL path prefix on the proxy |
| [0003](0003-entity-granularity.md) | Entity granularity and line attribution |
| [0004](0004-line-matching-rules.md) | Line-fingerprint matching rules and defaults |
| [0005](0005-notice-injection.md) | Staleness notices go at the end of the last user message, once |
| [0006](0006-runs-and-worktrees.md) | Runs, worktree layout, and run-scoped storage |
| [0007](0007-staleness-rules.md) | How the staleness rules are evaluated |
| [0008](0008-claims-via-gitforge-mcp.md) | Agents claim entities through GitForge's MCP endpoint, stored by Weave |
| [0009](0009-merge-queue.md) | Merge queue: submit over MCP, merge in an integration worktree, land carefully |
| [0010](0010-dashboard-and-demo.md) | Dashboard from the event log, TypeScript UI, packaged demo |
| [0011](0011-evaluation.md) | Evaluation with scripted collisions, layer switches and labeled prompts |
| [0012](0012-forge-shell.md) | Forge shell: projects, issues with approved plans, roles, evidence PRs |
| [0013](0013-ui-verification.md) | UI verification: before/after screenshots, SSIM diffs, evidence branch |
| [0014](0014-desktop-app.md) | Desktop app: a Tauri window around the engine's own web UI |
| [0015](0015-waiting-and-coordination.md) | Blocked agents wait for claims; a coordinator decides what waiting cannot |
