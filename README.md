# GitForge

> Working name.

An agentic git forge for your desktop: a team of AI agents builds on your repo concurrently, and
GitForge tracks what each agent **sees** and **changes**, catches conflicts before and after they
happen, and proves every change works before it reaches you.

![GitForge dashboard: three agents, claims, staleness warnings and the merge queue](docs/assets/demo.gif)

## Quick start

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/) and git. No API key is needed, and the
demo costs $0.

```bash
git clone <repository-url> gitforge && cd gitforge
uv sync
uv run gitforge demo
```

`gitforge demo` creates a throwaway repo in `./gitforge-demo` and runs three scripted agents
against a fake model, with the dashboard open in your browser:

1. dev-1 reads the pricing code. dev-2 **claims** `calculate_price`, and dev-1 is warned
   *before* anything changes (amber).
2. dev-2 changes it. Every agent that has that code in context is notified with a diff (red).
3. dev-2 submits a change that breaks the tests. The merge queue **rejects** it and sends the
   failing test output back. dev-2 fixes it and resubmits, and the merge lands on `main`.
4. dev-3 changed another function in the same file. Weave merges the two cleanly.

Press Ctrl+C to close the dashboard. Replay the run later with
`uv run gitforge dashboard --repo gitforge-demo/shop`.

For entity-level merges and shared claims, install [Weave](https://github.com/Ataraxy-Labs/weave)
0.7.1 (`brew install weave`). Without it, the demo falls back to plain git merges and in-memory
claims.

## What it does

- **Perception.** A local model proxy logs every call and reports which functions, methods and
  classes each model actually saw, using tree-sitter entities and line fingerprints.
- **Staleness notices.** When code an agent has seen changes in another agent's worktree or
  on the target branch, the agent's next model call carries a notice with an entity-level diff.
- **Claims and early warnings.** Agents claim entities through GitForge's MCP endpoint, with
  claims stored by Weave. Agents with that code in context are warned before it changes.
- **Waiting and coordination.** An agent that finds an entity claimed calls
  `wait_for_release`. It gets the claim once the holder's change has landed, with that change
  merged into its workspace. A wait that would deadlock or times out goes to an optional
  coordinator agent, which tells each agent involved what to do. Agents that end a run
  without landed work are flagged as incomplete.
- **Merge queue.** Agents call `submit_work`. GitForge merges one branch at a time with Weave,
  runs your tests, and lands only verified merges. Failures go back to the agent.
  Same-entity conflicts can go to a resolver agent.
- **Dashboard.** A live graph shows agents and entities: dashed edges for code in context,
  solid edges for claims, amber and red for warnings and changes. Next to it are the merge
  queue and an activity feed. It replays any past run.

## Results

`gitforge eval run` plays 9 scripted collisions (7 on the sample shop, 2 on more-itertools)
under four configurations, each adding one layer. Every run is $0 and reproduces exactly.

![Where each collision was first caught, per configuration](eval/results/stages.svg)

| Configuration | Final result correct | Broken merges landed | Rework | Stale calls |
| --- | --- | --- | --- | --- |
| `none` (plain git) | 5/9 | 4 | 3 | 4 |
| `weave` (Weave merges and claims) | 5/9 | 4 | 2 | 4 |
| `weave+perception` (plus notices) | 8/9 | 1 | 2 | 0 |
| `all` (plus the test gate and the resolver) | 9/9 | 0 | 1 | 0 |

Weave removes conflicts on edits to different entities. Notices and claim warnings catch the
collisions that merge cleanly but break the code. The test gate catches the one dependency an
agent never saw. Full tables, matching precision and recall, and caveats:
[eval/results/results.md](eval/results/results.md) and
[ADR 0011](docs/decisions/0011-evaluation.md). The agents are scripted to act on what they are
told. How often real models do is not measured yet.

```bash
uv sync --extra eval && uv run gitforge eval run   # about 10 minutes; writes eval/results/
```

## Work from issues

The forge shell takes a GitHub issue to a verified pull request. Nothing runs until you have
approved the acceptance criteria, and nothing is published without `--open`.

```bash
uv run gitforge project add https://github.com/you/shop   # clones into ~/.gitforge/projects/shop
uv run gitforge issue pull 12 -p shop       # GitHub issue #12 (via the gh CLI), or: issue new "..."
uv run gitforge issue plan gh-12 -p shop    # planner agent drafts criteria + tasks into plan.yaml
uv run gitforge issue approve gh-12 -p shop # after reviewing/editing .gitforge/issues/gh-12/plan.yaml
uv run gitforge issue run gh-12 -p shop     # one dev agent per task, then QA, tests, evidence.md
uv run gitforge issue pr gh-12 -p shop --open   # push gitforge/issue/gh-12, open the PR
```

Agents work in roles: `dev`, `qa`, `resolver` and `planner` are built in (`gitforge roles`).
Add or override roles with `.gitforge/roles/<name>.yaml` in the project. The pull request
body is the evidence report: who approved the criteria, each criterion's QA verdict and
evidence, what each agent merged, and the final test run. See
[ADR 0012](docs/decisions/0012-forge-shell.md).

For a project with a UI, add a `ui:` section to `.gitforge/project.yaml`:

```yaml
ui:
  start: [npm, run, dev, --, --port, "{port}"]   # how to start the app ({port} is picked free)
  pages: [/, /cart]                               # captured before and after the issue's work
```

The QA agent then compares before/after screenshots of those pages (and any others it
chooses), with an SSIM diff that marks changed areas. The PR shows the before, after and
diff images. The images live on a separate `gitforge/evidence` branch, never in your code.
This needs `uv sync --extra ui` and `uv run playwright install chromium`. See
[ADR 0013](docs/decisions/0013-ui-verification.md).

## Desktop app

Everything above is also in a desktop app: projects, issues, plan review and approval, runs
with the live dashboard, evidence with screenshots, and opening the pull request (after an
explicit confirmation). Run the same UI in a browser with `uv run gitforge app`, or build the
desktop app (Tauri, with the engine bundled) for macOS, Linux and Windows: see
[docs/desktop.md](docs/desktop.md).

## Run real agents

Write a run file (the format is documented in [config.py](src/gitforge/config.py)):

```yaml
repo: ../shop                     # any git repo with Python code
coordinator: weave                # claim store (or "memory")
proxy: {upstream: https://api.anthropic.com}
merge:
  verify: [python, -m, pytest, -q]  # gate for every merge
  resolver: {preset: claude-code, model: claude-haiku-5-5}
coordination:                     # optional
  wait_timeout: 300               # seconds an agent waits for a claim
  coordinator: {preset: claude-code, model: claude-haiku-5-5}   # deadlocks, long waits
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
uv run gitforge init --repo ../shop      # Weave merge driver (tracked files untouched)
uv run gitforge run my-run.yaml --open   # agents + live dashboard
uv run gitforge claims --repo ../shop    # active claims
uv run gitforge inspect ../shop/.gitforge/logs/dev-1/<run>.jsonl --repo ../shop
uv run gitforge usage --repo ../shop     # tokens and cost of the latest run, per agent
uv run gitforge clean --repo ../shop     # remove worktrees (agent branches are kept)
```

The Claude Code preset connects each agent to GitForge's MCP endpoint
(`http://127.0.0.1:8787/agents/<id>/mcp`, with tools `claim_entity`, `wait_for_release`,
`release_entity`, `list_claims`, `submit_work` and, with a coordinator, `request_coordination`).
It loads only that MCP server. It tells the agent that it runs unattended, to claim before
editing, to wait for claimed code instead of stopping, and to submit when done. Verified
merges fast-forward the target branch, including your checkout if it is on that branch and
clean. Each coordinator case's prompt is saved as `.gitforge/runs/<run>/case-N.md`. Ctrl+C
stops a run cleanly. See [ADR 0015](docs/decisions/0015-waiting-and-coordination.md).

The proxy can also run on its own: `uv run gitforge proxy`, then point an agent at
`ANTHROPIC_BASE_URL=http://127.0.0.1:8787/agents/<id>`.

More scripted scenarios are in [eval/scenarios/](eval/scenarios/). Each runs against a git copy
of the sample shop: `two-agent-collision`, `predicted-claim`, `broken-merge`,
`conflict-resolver`, `claim-wait` and `deadlock-coordinator`.

## Development

```bash
uv run pytest            # tests (no network, no model calls; Weave tests skip if it is missing)
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # type check (strict)
uv run pre-commit install

cd ui/dashboard && npm ci  # dashboard UI (TypeScript); only needed to change the UI
npm run check && npm test && npm run build   # build output is committed

uv run playwright install chromium && uv run python scripts/record_demo.py  # re-record the GIF
```

| Path | Contents |
| --- | --- |
| `src/gitforge/` | Engine, one package per layer (`perception`, `proxy`, `workspace`, `intent`, `staleness`, `merge`, …). `forge.py` wires a run together. |
| `src/gitforge/dashboard/` | Dashboard server and the built UI (`static/`). |
| `src/gitforge/demo/` | `gitforge demo`: the sample shop repo and the showcase scenario. |
| `ui/dashboard/` | Dashboard UI sources (TypeScript, Cytoscape.js), built with esbuild. |
| `tests/` | Unit, real-git integration, replay and end-to-end tests. |
| `eval/scenarios/` | Scripted collision scenarios. |
| `docs/decisions/` | Architecture decision records. |
