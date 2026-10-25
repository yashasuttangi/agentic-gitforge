# GitForge

> Working name.

An agentic git forge for your desktop: a team of AI agents builds on your repo concurrently, and
GitForge tracks what each agent **sees** and **changes**, catches conflicts before and after they
happen, and proves every change works before it reaches you.

**Status:** Phases 1–4 (perception, staleness, intent, merge and verify) are built. See [DEVELOPMENT.md](DEVELOPMENT.md) for the full plan.

## What works today

- **Model proxy.** It forwards Anthropic Messages API calls (streaming included) and logs every
  model call to JSONL with token counts.
- **Perception.** It parses Python code into entities (functions, methods, classes) with
  tree-sitter, then reports which entities appeared in each model call.
- **Parallel agents.** `gitforge run` starts each agent in its own git worktree and points it
  at the proxy.
- **Staleness notices.** When another agent changes code an agent has seen, or that code
  changes on the target branch, the agent's next model call carries a notice with an
  entity-level diff.
- **Claims and early warnings.** Agents claim entities through GitForge's MCP endpoint, with
  claims stored by [Weave](https://github.com/Ataraxy-Labs/weave). Agents that have the claimed
  code in context are warned *before* it is changed.
- **Merge queue.** Agents call `submit_work`. GitForge merges one branch at a time with Weave,
  runs your tests, and lands only verified merges. Failures go back to the agent, which fixes
  them and resubmits. Same-entity conflicts can go to a resolver agent.

## Quick start

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), and Weave 0.7.1 for claims
(`brew install weave`).

```bash
uv sync
```

### See a collision at $0

Two scripted agents and a fake model upstream, so no API key is needed:

```bash
# A git copy of the sample repo, next to this project
cp -r tests/fixtures/sample_repo ../shop
(cd ../shop && git init -b main && git add . && git commit -m "initial")

uv run gitforge run eval/scenarios/two-agent-collision/run.yaml
```

dev-1 reads `shop/pricing.py`, then dev-2 edits `calculate_price` in its own worktree.
dev-1's next model call contains the notice. It is logged under `injected` in
`../shop/.gitforge/logs/dev-1/<run>.jsonl`, and the database is `../shop/.gitforge/gitforge.db`.

### See a conflict predicted before it happens

```bash
uv run gitforge init --repo ../shop       # Weave merge driver via .git/info/attributes
uv run gitforge run eval/scenarios/predicted-claim/run.yaml
```

dev-2 claims `calculate_price` first. dev-1, which has that code in context, is warned on
its next call. Only then does dev-2 edit it, and dev-1 then gets the diff.

### See a broken merge rejected, and a conflict resolved

```bash
uv run gitforge run eval/scenarios/broken-merge/run.yaml
uv run gitforge run eval/scenarios/conflict-resolver/run.yaml
```

In the first, dev-1's submission breaks the tests, so it is rejected with the test output.
dev-1 fixes it, resubmits, and main is fast-forwarded. In the second, two agents change the
same line of `calculate_price`, and a resolver agent combines them before the tests run.

### Run real agents

Write a run file (the format is documented in [config.py](src/gitforge/config.py)):

```yaml
repo: ../shop
coordinator: weave                # claim store (or "memory")
proxy: {upstream: https://api.anthropic.com}
merge:
  verify: [python, -m, pytest, -q]  # gate for every merge
  resolver: {preset: claude-code, model: claude-haiku-5-5}
agents:
  - id: dev-1
    preset: claude-code
    model: claude-haiku-5-5
    task: Add a bulk discount to calculate_price for quantities over 100.
  - id: dev-2
    preset: claude-code
    model: claude-haiku-5-5
    task: Make calculate_tax round half up.
```

```bash
uv run gitforge init --repo ../shop
uv run gitforge run my-run.yaml
uv run gitforge inspect ../shop/.gitforge/logs/dev-1/<run>.jsonl --repo ../shop
uv run gitforge claims --repo ../shop    # active claims
uv run gitforge clean --repo ../shop     # remove worktrees (agent branches are kept)
```

The Claude Code preset connects each agent to GitForge's MCP endpoint
(`http://127.0.0.1:8787/agents/<id>/mcp`, tools `claim_entity`, `release_entity`,
`list_claims`, `submit_work`). It loads only that MCP server, and tells the agent to claim
before editing and to submit when done. Verified merges fast-forward the target branch,
including your checkout if it is on that branch and clean.

The proxy can also run on its own: `uv run gitforge proxy`, then point an agent at
`ANTHROPIC_BASE_URL=http://127.0.0.1:8787/agents/<id>`.

## Development

```bash
uv run pytest            # tests (no network, no model calls; Weave tests skip if it is missing)
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # type check (strict)
uv run pre-commit install
```

| Path | Contents |
| --- | --- |
| `src/gitforge/` | Engine, one package per layer (`perception`, `proxy`, `workspace`, `staleness`, …). `forge.py` wires a run together. |
| `tests/unit`, `tests/integration`, `tests/replay`, `tests/e2e` | Unit tests, real-git integration tests, perception replay, and full scripted runs. |
| `tests/fixtures/sample_repo/` | Small Python shop used as the target repo during development. |
| `tests/fixtures/sessions/` | Recorded sessions and expected context sets. |
| `eval/scenarios/` | Scripted collision scenarios (run with `gitforge run`). |
| `docs/decisions/` | Architecture decision records. |
