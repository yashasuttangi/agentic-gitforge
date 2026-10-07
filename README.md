# GitForge

> Working name.

An agentic git forge for your desktop: a team of AI agents builds on your repo concurrently, and
GitForge tracks what each agent **sees** and **changes**, catches conflicts before and after they
happen, and proves every change works before it reaches you.

**Status:** Phase 1 (Perception) is in progress. See [DEVELOPMENT.md](DEVELOPMENT.md) for the full plan.

## What works today

- **Model proxy.** It forwards Anthropic Messages API calls (streaming included) and logs every
  model call to JSONL with token counts.
- **Perception.** It parses Python code into entities (functions, methods, classes) with
  tree-sitter, then reports which entities appeared in each model call.

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync

# 1. Start the proxy (forwards to https://api.anthropic.com by default)
uv run gitforge proxy

# 2. Point an agent at it, with one URL prefix per agent
ANTHROPIC_BASE_URL=http://127.0.0.1:8787/agents/dev-1 <your-agent-cli>

# 3. See which code entities the model saw in each call
uv run gitforge inspect .gitforge/logs/dev-1/<session>.jsonl --repo path/to/repo
```

Try `inspect` without an API key on the bundled example session:

```bash
uv run gitforge inspect tests/fixtures/sessions/synthetic-tax-fix/log.jsonl \
    --repo tests/fixtures/sample_repo
```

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
| `src/gitforge/` | Engine, one package per layer (`perception`, `proxy`, `entities`, …). Packages for later phases are placeholders. |
| `tests/unit`, `tests/integration`, `tests/replay` | Fast tests; replay tests check perception against hand-labelled sessions. |
| `tests/fixtures/sample_repo/` | Small Python shop used as the target repo during development. |
| `tests/fixtures/sessions/` | Recorded sessions and expected context sets. |
| `docs/decisions/` | Architecture decision records. |
| `eval/` | Collision scenarios and evaluation (phase 6). |
