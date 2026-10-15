# GitForge

> Working name.

An agentic git forge for your desktop: a team of AI agents builds on your repo concurrently, and
GitForge tracks what each agent **sees** and **changes**, catches conflicts before and after they
happen, and proves every change works before it reaches you.

**Status:** Phase 2 (parallel agents and staleness) is in progress. See [DEVELOPMENT.md](DEVELOPMENT.md) for the full plan.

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

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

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

### Run real agents

Write a run file (the format is documented in [config.py](src/gitforge/config.py)):

```yaml
repo: ../shop
proxy: {upstream: https://api.anthropic.com}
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
uv run gitforge run my-run.yaml
uv run gitforge inspect ../shop/.gitforge/logs/dev-1/<run>.jsonl --repo ../shop
uv run gitforge clean --repo ../shop     # remove worktrees (agent branches are kept)
```

The proxy can also run on its own: `uv run gitforge proxy`, then point an agent at
`ANTHROPIC_BASE_URL=http://127.0.0.1:8787/agents/<id>`.

## Development

```bash
uv run pytest            # tests (no network, no model calls)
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
