# GitForge — Development Guide

> Working name. Rename freely.

An agentic git forge for your desktop: a team of AI agents builds on your repo concurrently, and the forge tracks what each agent **sees** and **changes**, catches conflicts before and after they happen, and **proves every change works** before it reaches you.

This document is the single source of truth for building version 1. Keep it updated as decisions change.

---

## 1. The problem

When several coding agents work on one repo at the same time, they break each other's work silently:

- Agent A reads `calculate_price()` and builds a fix that relies on it.
- Agent B changes `calculate_price()` at the same time.
- Their edits don't overlap, so git merges cleanly, and the result is broken.

Nothing edited the same line. The real problem is that **something A relied on changed while A was working.** Existing tools either don't notice, or only see the subset of reads that go through official tool calls.

## 2. The approach

Four layers, each answering one question:

| Layer | Question | Mechanism |
|---|---|---|
| **Perception** | What has each model actually seen? | Local model proxy + line fingerprints + tree-sitter entity mapping |
| **Intent** | What is each agent about to change? | Claims via GitForge's MCP endpoint, stored by Weave ([ADR 0008](docs/decisions/0008-claims-via-gitforge-mcp.md)) |
| **Merge** | How do parallel changes combine? | Weave merge driver in a merge queue; resolver agent for same-entity conflicts ([ADR 0009](docs/decisions/0009-merge-queue.md)) |
| **Verification** | Does the merged result work? | Merge queue: merge one at a time, run tests (+ screenshots for UI), reject on failure |

Conflicts are caught at three points:

1. **Predicted**: a claim overlaps another agent's current context → early warning.
2. **Detected**: a change makes an agent's context stale → live notice injected into its next model call.
3. **Caught**: a merge breaks tests → rejected and sent back.

A forge shell (projects, issues, agent roles, desktop UI, PRs) wraps the engine.

---

## 3. Architecture

```
            ┌─────────────────────────── Desktop app (Tauri, later) ───────────────────────────┐
            │                         Dashboard (web UI over WebSocket)                         │
            └──────────────────────────────────────────┬────────────────────────────────────────┘
                                                       │ events
┌──────────────────────────────────────────── Python engine (local daemon) ─────────────────────────────────────────┐
│                                                                                                                    │
│  Agent runner ──► agents (off-the-shelf CLIs), one git worktree each                                              │
│        │                         │ model calls                                                                     │
│        │                         ▼                                                                                 │
│        │                 Model proxy ──► real model API                                                            │
│        │                   │   ▲                                                                                   │
│        │        prompts    │   │ stale-context notices                                                            │
│        │                   ▼   │                                                                                   │
│        │            Perception (fingerprint index + matcher) ──► context sets per agent                           │
│        │                                                                                                           │
│        ├──► Workspace watcher (worktrees) ──► changed entities per agent                                          │
│        ├──► Intent (MCP claims → Weave)    ──► claimed entities per agent                                         │
│        │                                                                                                           │
│        │            Staleness engine: context ∩ (claims ∪ changes) ──► predicted / detected events               │
│        │                                                                                                           │
│        └──► Merge queue ──► Weave merge ──► tests / screenshots ──► accept | reject → back to agent               │
│                                                                                                                    │
│  Store: SQLite          Event bus: in-process, typed events                                                       │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Tech stack

| Part | Choice | Notes |
|---|---|---|
| Language | Python 3.12+ | Entire engine |
| Proxy | FastAPI + `httpx` | Must pass through streaming (SSE) responses |
| Parsing | `py-tree-sitter` + Python grammar | Python repos only in v1 |
| File watching | `watchdog` | One watcher per worktree |
| Git | git CLI via `subprocess` | Worktrees, branches, merges |
| Merge + claims | Weave CLI 0.7.1 (Homebrew; MIT OR Apache-2.0) | Pinned; wrapped behind `Coordinator` / `MergeEngine`. Agents claim through GitForge's MCP endpoint, not `weave-mcp` directly |
| Store | SQLite (`sqlite3`) | One file per project, append-only migrations |
| Agents | Claude Code first (`claude -p`), any CLI via a command template | Must support a custom API base URL (`ANTHROPIC_BASE_URL`) and MCP |
| GitHub | `gh` CLI | Issues in, pull requests out; `gh` handles authentication |
| UI verification | Playwright (Python), scikit-image, Pillow | Optional `ui` extra; `playwright install chromium` ([ADR 0013](docs/decisions/0013-ui-verification.md)) |
| Dashboard | FastAPI WebSocket (`websockets`) + TypeScript, Cytoscape.js, esbuild | Graph of agents ↔ entities; built bundle committed ([ADR 0010](docs/decisions/0010-dashboard-and-demo.md)) |
| Desktop | Tauri 2, engine as a sidecar binary (PyInstaller) | Built in phase 9 ([ADR 0014](docs/decisions/0014-desktop-app.md)); UI = the engine's own web app |
| Tooling | `uv`, `ruff`, `mypy`, `pytest`, `hypothesis`, `typer` | Run files are YAML (`PyYAML`) |
| Evaluation | scripted agents + fake upstream; matplotlib (optional `eval` extra) | `gitforge eval run`, $0 and reproducible ([ADR 0011](docs/decisions/0011-evaluation.md)) |

---

## 5. Repository layout

Files marked *(later)* belong to phases not built yet; their packages exist as placeholders.

```
gitforge/
├── DEVELOPMENT.md              # this file
├── README.md                   # user-facing quick start
├── pyproject.toml
├── src/gitforge/
│   ├── cli.py                  # typer entry point: init / run / demo / dashboard / proxy / inspect / claims / clean / eval / roles / app
│   ├── config.py               # settings + YAML run file (agents, proxy, perception, merge, layers)
│   ├── forge.py                # wires all layers together for one `gitforge run`
│   ├── serving.py              # embedded uvicorn servers; Ctrl+C / SIGTERM stop runs cleanly
│   ├── store/
│   │   ├── db.py               # connection, migrations
│   │   ├── models.py           # table definitions (ordered migrations)
│   │   └── recorder.py         # event bus -> SQLite
│   ├── events/
│   │   ├── models.py           # typed event dataclasses
│   │   └── bus.py              # thread-safe pub/sub
│   ├── entities/
│   │   ├── models.py           # Entity / EntityRecord
│   │   ├── parser.py           # tree-sitter: file -> entities with byte ranges
│   │   └── versions.py         # version hash -> source text (for diffs)
│   ├── perception/
│   │   ├── fingerprint.py      # line normalization + hashing (winnowing later)
│   │   ├── index.py            # line-hash -> entity index, incremental updates
│   │   ├── matcher.py          # prompt -> entities in context
│   │   ├── service.py          # one index per agent worktree
│   │   └── replay.py           # context sets from recorded logs
│   ├── proxy/
│   │   ├── app.py              # FastAPI proxy, streaming pass-through
│   │   ├── calllog.py          # JSONL call log
│   │   ├── hooks.py            # before/after-call extension points
│   │   ├── inject.py           # perceive calls, add stale-context notices
│   │   ├── fake_upstream.py    # $0 model upstream for scripted runs
│   │   └── providers/          # one adapter per API format (anthropic.py, sse.py)
│   ├── workspace/
│   │   ├── git.py              # git CLI wrapper
│   │   ├── worktrees.py        # create/remove worktrees per agent
│   │   ├── tracker.py          # worktree vs base -> changed entities
│   │   ├── watcher.py          # file events, target-branch polling
│   │   └── diff.py             # entity-level diffs for notices
│   ├── intent/
│   │   ├── coordinator.py      # Coordinator protocol + in-memory fake
│   │   ├── weave.py            # Weave CLI wrapper (claims, setup, version pin)
│   │   └── claims.py           # claim service: coordinator + events + engine, wait queues
│   ├── coordination/           # ADR 0015, layer 2
│   │   ├── cases.py            # requests grouped into cases, decisions, fallbacks
│   │   ├── runtime.py          # the coordinator agent in a run (worktree, prompt, tools)
│   │   ├── prompt.py           # the case as the coordinator sees it
│   │   ├── mailbox.py          # instructions injected into running agents' next call
│   │   └── tools.py            # request_coordination / resolve_case
│   ├── mcp/
│   │   ├── server.py           # minimal MCP server (Streamable HTTP, JSON), pluggable tools
│   │   └── tools.py            # claim / wait_for_release / release / list_claims / submit_work
│   ├── staleness/
│   │   ├── engine.py           # predicted / pending / confirmed, dedup
│   │   └── notices.py          # notice rendering
│   ├── merge/
│   │   ├── engine.py           # MergeEngine protocol: git + Weave, in an integration worktree
│   │   ├── conflicts.py        # entity-level conflicts from merge stages
│   │   ├── resolver.py         # resolver agent for same-entity conflicts
│   │   ├── landing.py          # careful fast-forward of the target branch
│   │   ├── queue.py            # one-at-a-time merge queue
│   │   ├── submit.py           # agent submissions (commit, queue, report)
│   │   └── sync.py             # bring landed work into a waiter's worktree
│   ├── verify/
│   │   ├── tests.py            # run the target repo's tests (in a worktree, or on any ref)
│   │   ├── screenshots.py      # start the app at two commits, Playwright before/after
│   │   └── visual.py           # SSIM diff + highlighted diff image (scikit-image)
│   ├── agents/
│   │   ├── runner.py           # launch agents with proxy env + worktree
│   │   ├── presets.py          # built-in launchers (Claude Code)
│   │   ├── scripted.py         # scripted fake agent for tests and demos
│   │   └── roles/              # role loader + built-in roles (dev, qa, resolver, planner YAML)
│   ├── dashboard/
│   │   ├── server.py           # runs API + WebSocket stream of the event log
│   │   └── static/             # index.html, style.css, app.js (built from ui/dashboard)
│   ├── demo/
│   │   ├── setup.py            # `gitforge demo` workspace: git repo + filled-in run file
│   │   ├── scenario/           # paced three-agent showcase (run file + agent scripts)
│   │   └── sample_repo/        # small Python shop used by the demo, the tests and the eval
│   ├── projects/
│   │   ├── registry.py         # ~/.gitforge/projects.yaml, cloning, per-project settings (project.yaml)
│   │   └── cli.py              # `gitforge project add / list / remove`
│   ├── issues/
│   │   ├── models.py           # Issue, Plan (criteria + tasks, approval hash)
│   │   ├── store.py            # .gitforge/issues/<id>/: issue.md, plan.yaml, evidence, pr.md
│   │   ├── github.py           # gh CLI: read issues, create pull requests
│   │   ├── tools.py            # MCP tools: submit_plan (planner), report_criteria + capture_screenshots (qa)
│   │   ├── planning.py         # planner run -> draft plan
│   │   ├── runs.py             # approved plan -> dev agents -> QA -> tests on the issue branch
│   │   ├── evidence.py         # evidence report (also the PR body)
│   │   ├── pr.py               # push + gh pr create (only with --open)
│   │   └── cli.py              # `gitforge issue new / pull / list / show / plan / approve / run / pr`
│   ├── app/
│   │   ├── server.py           # app server: projects/issues API, jobs, per-project dashboards
│   │   ├── jobs.py             # background jobs (one per project), cancellable engine runs
│   │   ├── environment.py      # sidecar runtime: login-shell PATH, stop on `quit` / stdin EOF
│   │   ├── cli.py              # `gitforge app`
│   │   └── static/             # index.html, style.css, app.js (built from ui/app)
│   └── eval/                   # `gitforge eval`: phase 6 evaluation
│       ├── configs.py          # the four layer configurations
│       ├── scenarios.py        # scenario.yaml -> run config per configuration
│       ├── repos.py            # sample shop + pinned real repo (more-itertools), fresh git copy per run
│       ├── runner.py           # one scenario x configuration run, final check on the target branch
│       ├── metrics.py          # first stage that caught the collision, rework, stale calls, cost
│       ├── matching.py         # labeled prompts -> matcher precision/recall
│       ├── report.py           # results.json + results.md
│       └── plots.py            # SVG plots (optional matplotlib extra)
├── ui/dashboard/               # dashboard UI sources (TypeScript), tests, esbuild config
├── ui/app/                     # app UI sources (projects, issues, plans, evidence)
├── desktop/                    # Tauri shell: splash page, src-tauri (Rust), icons; engine = sidecar
├── scripts/build_sidecar.py    # PyInstaller build of the engine for the desktop app
├── scripts/record_demo.py      # records docs/assets/demo.gif with Playwright
├── eval/
│   ├── scenarios/              # evaluation scenarios (scenario.yaml) + showcase run files
│   └── results/                # committed output of `gitforge eval run` (tables, JSON, plots)
├── tests/
│   ├── unit/ integration/ replay/ e2e/
│   └── fixtures/sessions/      # recorded sessions + hand-checked context sets
└── docs/
    ├── assets/                 # README GIF and screenshot
    ├── decisions/              # short architecture decision records
    └── blog/                   # drafts for each checkpoint post
```

---

## 6. Core concepts and data model

### Entities
A function, method, or class, identified by `file::qualified_name` (e.g. `shop/pricing.py::calculate_price`).
Each has a **version**: a content hash of its normalized source text.

### Context set
The entities whose source appeared in an agent's **most recent** model request.
Recomputed on every call, so entities that drop out of context (compaction, truncation) expire automatically.

### Claims
Entities an agent has declared it will modify. Agents claim through GitForge's MCP endpoint; claims are stored by Weave.

### Changes
Entities whose version differs between an agent's worktree and the base commit it started from.

### Staleness rules

For agent **A** with entity **e** in its context at version **v**:

| Event | Condition |
|---|---|
| **Predicted** | Another agent **B** holds a claim on **e** |
| **Detected (pending)** | **e** has a different version in **B**'s worktree |
| **Detected (confirmed)** | **e** has a different version on the main branch than **v** |

On *pending* or *confirmed*, queue a notice for A's next model call containing the entity name and an entity-level diff.
On *predicted*, the notice names the claiming agent (there is no diff yet).
Deduplicate: notify once per (agent, entity, new version); for *predicted*, once per (agent, entity, claiming agent).
Queued notices are re-checked before delivery and dropped (with an event) if their cause no longer holds.
Details: [ADR 0007](docs/decisions/0007-staleness-rules.md).

### Tables (SQLite)

Built so far (rows carry `run_id`, since agent ids repeat across runs; [ADR 0006](docs/decisions/0006-runs-and-worktrees.md)):

```
runs(id, repo, target_branch, base_commit, ts)
agents(run_id, id, role, worktree_path, branch, base_commit, status, returncode)
model_calls(id, run_id, agent_id, ts, log_path, status_code, tokens_in, tokens_out, cost)
context_entities(call_id, entity_id, version)
changes(id, run_id, agent_id, entity_id, old_version, new_version, ts)
staleness_events(id, run_id, kind, agent_id, entity_id, seen_version, new_version, cause_agent_id,
                 ts, notified, notified_call_id, dropped_reason)
claims(id, run_id, agent_id, entity_id, ts, released_ts)
merges(id, run_id, agent_id, branch, head_commit, message, status, reason, merged_commit,
       conflict_entities, resolved_by_resolver, test_passed, details, ts, finished_ts)
engine_errors(id, run_id, source, message, ts)
events(id, run_id, type, ts, payload)          -- every event as JSON; the dashboard streams it
tasks(run_id, issue_id, task_id, agent_id, role, intent_text, status, ts)        -- phase 7
criteria_results(run_id, issue_id, criterion_id, agent_id, verdict, evidence, ts)
```

Issues, plans and evidence are files in `<repo>/.gitforge/issues/<id>/`, so a human can read
and edit them; the database records what each run did with them.

The fingerprint index (`entities`, `line_index` in the original sketch) stays in memory: it is
rebuilt from worktrees in milliseconds and would otherwise need invalidation on every edit.

Raw request/response bodies go to files under `.gitforge/logs/` (JSONL), not the database.
These logs enable **free replay**: re-running perception on saved prompts without calling the model.

---

## 7. Key interfaces

External tools (Weave, agent CLIs, model APIs) sit behind small protocols so they can be swapped or faked in tests.

```python
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Entity:
    id: str          # "file::qualname"
    version: str     # content hash


class Coordinator(Protocol):
    def claim(self, agent_id: str, entity_id: str) -> bool: ...
    def release(self, agent_id: str, entity_id: str) -> None: ...
    def claims_of(self, agent_id: str) -> set[str]: ...
    def holders(self, entity_id: str) -> set[str]: ...


class MergeEngine(Protocol):
    def merge(self, target_branch: str, agent_branch: str) -> "MergeResult": ...


class Matcher(Protocol):
    def entities_in(self, prompt_text: str) -> set[Entity]: ...


class Verifier(Protocol):
    def verify(self, worktree_path: str) -> "VerificationResult": ...
```

Provide fakes for each (`InMemoryCoordinator`, `GitMergeEngine`, etc.) so most tests run without Weave or any model.

---

## 8. Build plan

Each phase ends with a tagged release and a post-able checkpoint. Phases 1–6 are the engine; 7–9 are the forge shell.

### Phase 1 — Perception (weeks 1–3)
- [x] Proxy forwards requests for one API format, including streaming
- [x] Every request/response logged to JSONL with token counts
- [x] tree-sitter parser extracts entities with byte ranges from the sample repo
- [x] Line fingerprint index (skip trivial lines below a length threshold)
- [x] Matcher returns entities present in a prompt
- [x] CLI: `gitforge inspect <log>` prints entities seen per call

**Done when:** for a recorded session, the reported context set matches a hand-checked list on at least 3 sessions.
**Status:** built (Anthropic Messages adapter). The replay harness and one synthetic session exist in
`tests/fixtures/sessions/`; the 3 real hand-checked sessions are still to be recorded.
**Checkpoint post:** "I used plagiarism detection to see what my AI agent saw."

### Phase 2 — Parallel agents and staleness (weeks 4–5)
- [x] Agent runner creates one worktree per agent and launches it with the proxy URL
- [x] Watcher maps file changes to changed entities
- [x] Staleness engine emits *pending* and *confirmed* events
- [x] Notice injection into the next outgoing request
- [x] Deduplication of notices

**Done when:** a scripted two-agent collision produces a notice, and the second agent's next call contains it.
**Status:** met by `eval/scenarios/two-agent-collision` (in-process and end-to-end tests). Not yet tried with real agents.
**Checkpoint:** short clip of an agent changing course after a notice.

### Phase 3 — Weave intent (weeks 6–7)
- [x] `gitforge init` runs Weave setup on the target repo
- [x] Agents claim entities through GitForge's MCP endpoint (Weave-backed; [ADR 0008](docs/decisions/0008-claims-via-gitforge-mcp.md))
- [x] Claims stored and shown; *predicted* events fire on claim/context overlap
- [x] Coordinator protocol implemented by both Weave and an in-memory fake

**Done when:** a predicted warning fires before the conflicting write happens in a scripted scenario.
**Status:** met by `eval/scenarios/predicted-claim` (end-to-end test with real Weave 0.7.1; in-memory
fallback in CI). `gitforge init` uses `weave setup --local`; `gitforge claims` shows active claims.
The MCP endpoint passes the official MCP SDK client; a real Claude Code run is still to be tried.
**Checkpoint post:** "Warning AI agents about conflicts before they happen."

### Phase 4 — Merge and verify (weeks 8–9)
- [x] Merge queue: one agent branch at a time into the target branch
- [x] Weave merge, then run the target repo's tests
- [x] On failure: reject, send failure output back to the agent, re-queue
- [x] Same-entity conflicts routed to the resolver agent (both intents + both diffs)

**Done when:** a deliberately broken merge is rejected and the responsible agent receives the failure.
**Status:** met by `eval/scenarios/broken-merge`; same-entity conflicts by `eval/scenarios/conflict-resolver`
(end-to-end tests, real Weave). Agents submit with the `submit_work` MCP tool and wait for the outcome
([ADR 0009](docs/decisions/0009-merge-queue.md)).
**Checkpoint:** end-to-end pipeline demo.

### Phase 5 — Dashboard and v1.0 (week 10)
- [x] Live graph: agents, entities, claim edges (solid), context edges (dashed), amber/red states
- [x] Merge queue panel
- [x] README with GIF and three-command quick start

**Done when:** a new user can run the demo scenario from the README alone.
**Status:** met: the README's three commands (`git clone`, `uv sync`, `uv run gitforge demo`) run the
showcase from a fresh copy of the repository; `gitforge dashboard` replays any run
([ADR 0010](docs/decisions/0010-dashboard-and-demo.md)). Version bump and v1.0 tag still to do.
**Checkpoint:** launch post with the demo video.

### Phase 6 — Evaluation (weeks 11–12)
- [x] 5–10 scripted collision scenarios on the sample repo (and one real repo): 7 on the sample shop, 2 on more-itertools 11.2.1
- [x] Configurations: none / Weave only / Weave + perception / all layers (run-file `layers:` switches)
- [x] Metrics: conflicts caught per stage, broken merges, wasted agent work (rework, stale calls), tokens and cost
- [x] Matching precision/recall against labeled context sets (generated prompts labeled by construction, plus the hand-checked session)

**Done when:** results table and plots are reproducible with `gitforge eval run`.
**Status:** met: `gitforge eval run` writes `eval/results/` (tables, JSON, SVG plots). Two
consecutive runs produced identical files. Final result correct in 5/9 scenarios with plain
git, 5/9 with Weave, 8/9 with notices added and 9/9 with every layer
([results](eval/results/results.md), [ADR 0011](docs/decisions/0011-evaluation.md)). The agents
are scripted to act on what they are told; real-agent runs (and the real sessions for phase 1)
still need the spending cap.
**Checkpoint post:** results with real numbers.

### Phase 7 — Forge shell (weeks 13–16)
- [x] Projects from a GitHub repo URL (`gitforge project add`, cloned into `~/.gitforge/projects/`)
- [x] Issues → acceptance criteria (human-approved) → tasks (GitHub via `gh` or local; planner agent drafts, `gitforge issue approve`)
- [x] Built-in roles (dev, QA, resolver, planner) + custom roles from YAML (`.gitforge/roles/`)
- [x] Open a PR with an evidence report (`gitforge issue pr --open`; dry run by default)

**Status:** built ([ADR 0012](docs/decisions/0012-forge-shell.md)). Tested end to end
(`tests/e2e/test_issue_flow.py`): GitHub issue, planner draft, approval (withdrawn by edits),
two dev agents in parallel on `gitforge/issue/<id>`, QA verdicts, evidence and the pull
request. The test uses scripted agents, a fake model and a fake `gh`; real Claude Code and
real GitHub are still to be tried.

### Phase 8 — UI verification (weeks 17–18)
- [x] QA agent launches the app, takes before/after screenshots with Playwright (`capture_screenshots`; `ui:` in project.yaml)
- [x] Visual diff + model check against acceptance criteria (SSIM with scikit-image; the QA agent reads the images and reports verdicts)
- [x] Screenshots attached to the PR (orphan `gitforge/evidence` branch, embedded by URL)

**Status:** built ([ADR 0013](docs/decisions/0013-ui-verification.md)). Tested end to end
(`tests/e2e/test_ui_verification.py`): a dev agent changes a page, the QA agent captures and
diffs it, and the PR embeds the images from the evidence branch. Real Claude Code judging
screenshots is still to be tried.

### Phase 9 — Desktop app (weeks 19–21)
- [x] Tauri shell around the dashboard, plus projects, issues, plans, runs, evidence and PRs (`gitforge app`, `desktop/`)
- [x] Engine bundled as a sidecar binary (PyInstaller, `scripts/build_sidecar.py`)
- [x] Installers for macOS, Linux, Windows (`.github/workflows/desktop.yml`; unsigned unless signing secrets are set)

**Status:** built ([ADR 0014](docs/decisions/0014-desktop-app.md), [docs/desktop.md](docs/desktop.md)).
The macOS arm64 app was built and smoke-tested locally (the sidecar starts, the window loads
the app, and quitting stops the engine). Linux, Windows and macOS x86_64 build in CI, which
first runs when the repo is pushed.

### Phase 10 — Waiting and coordination (after the first real-model run)
The first run with real Claude Code agents found that a refused claim was a dead end: the
blocked agent asked a question nobody could answer and exited, recorded like a success.
- [x] `wait_for_release`: FIFO wait queues per entity; the claim passes to the next waiter once the holder's change has landed, and the target branch is merged into the waiter's worktree
- [x] Deadlock (wait cycle) detection and wait timeouts (`coordination.wait_timeout`)
- [x] Agents told they run unattended; agents that land no work flagged `incomplete`
- [x] Coordinator agent for deadlocks, long waits and `request_coordination`: cases of overlapping requests, one at a time; `resolve_case` decisions applied by GitForge; instructions injected into running agents
- [x] Dashboard: wait edges, deadlocks, coordinator decisions, incomplete agents

**Status:** built ([ADR 0015](docs/decisions/0015-waiting-and-coordination.md)). Tested end to
end with scripted agents (`eval/scenarios/claim-wait`, `eval/scenarios/deadlock-coordinator`).
Re-run with two real Claude Code agents (`claude-haiku-5-5`, both changing `calculate_price`):
dev-1's claim was refused, it called `wait_for_release`, got the claim 0.1 s after dev-2's
merge landed (5.2 s of waiting), and built its change on top; both merges landed, nobody was
incomplete, and the coordinator was never needed. The run cost $0.016.

### Token and cost tracking (after the re-run)
- [x] Every call records uncached input, cache writes (by TTL), cache reads, output, model and cost
- [x] Dated price table (`proxy/pricing.py`): per-model cache-read rates, Haiku 5.5's long-prompt rate card, fast mode; unknown models counted as unpriced
- [x] Run summary, `gitforge usage` (any past run, from its logs), `gitforge inspect`, the dashboard and the issue evidence show tokens and cost

---

## 9. Week 1 checklist

Do these before writing much code. Each one can change the design.

- [x] Confirm the chosen agent CLI supports a custom API base URL (this is how the proxy works): Claude Code, `ANTHROPIC_BASE_URL`
- [x] Confirm which API format it uses, and build that provider adapter first: Anthropic Messages
- [x] Confirm the agent can use MCP servers (needed for Weave claims in phase 3): `--mcp-config`, HTTP transport
- [x] Install Weave; check which claim tools `weave-mcp` exposes and how `weave setup` configures a repo (findings: [ADR 0008](docs/decisions/0008-claims-via-gitforge-mcp.md))
- [x] Check Weave's license file in the repo and pin a version: MIT OR Apache-2.0, pinned to 0.7.1
- [ ] Create the API account, **set a hard monthly spending cap**, choose a cheap fast model for development
- [x] Create `tests/fixtures/sample_repo/`: a small Python project with ~10–20 functions and real tests (now `src/gitforge/demo/sample_repo/`)
- [x] Set up `uv`, `ruff`, `mypy`, `pytest`, pre-commit, CI on GitHub Actions (workflow written; not pushed yet)

---

## 10. Testing strategy

- **Unit tests** for parser, fingerprinting, matcher, staleness rules, using fixtures, no network.
- **Property-based tests (Hypothesis)** for the staleness engine: generate random interleavings of reads, claims, and writes across agents; assert no stale dependency is ever missed and no notice is duplicated.
- **Scripted fake agents**: small Python scripts that send canned prompts through the proxy and edit files in known ways. Most integration tests use these, so they cost $0 and are deterministic.
- **Replay tests**: run perception over recorded real logs and compare against stored expected context sets.
- **Dashboard UI tests**: the event-folding state is unit-tested with `node --test` (`ui/dashboard/test/`); the server's WebSocket stream is tested from Python; CI checks the committed bundle matches the sources.
- **Signal tests**: Ctrl+C and SIGTERM during a run must stop every agent and exit promptly.
- **Evaluation**: `gitforge eval run` doubles as a regression check of the whole engine. Unit
  tests cover classification, labels and reports; end-to-end tests run scenarios without Weave.
- **Real-agent smoke tests**: a small number, run manually or nightly, under the spending cap.

---

## 11. Cost controls

- Hard spending cap on the API account, set before the first run.
- Cheap model for all development; stronger model only for final evaluation runs, if at all.
- Prefer fake agents and replayed logs; call real models only when behavior must be real.
- Log tokens and cost per model call; show running cost on the dashboard (done: `gitforge usage`, run summary, dashboard; list prices dated in `proxy/pricing.py`, the Console's Usage page is the bill of record).
- Expected total through phase 6: roughly $50–130.

---

## 12. Conventions

- Python 3.12+, full type hints, `mypy` clean.
- Small modules with one responsibility; external tools only behind protocols.
- Events are typed dataclasses on the event bus; the dashboard only consumes events.
- No silent failures: every rejected merge, failed match, or dropped notice is logged as an event.
- Short decision records in `docs/decisions/` for anything non-obvious (format: context, decision, alternatives, consequences).
- Every phase ends with a git tag and a blog draft in `docs/blog/`.

---

## 13. Open questions and risks

| Item | Risk | Plan |
|---|---|---|
| Prompt matching accuracy | Agents see truncated or reformatted code | Measured in phase 6 ([results](eval/results/results.md)): whole files, entities and reformatted code are matched with recall 1.0. Gaps: grep output (`path:N:` prefixes) and diff `-` lines are not stripped; on more-itertools, tiny methods with one fingerprinted line (`__iter__`) and near-duplicate functions cause false positives. Strip grep/diff prefixes; weigh rare lines over common ones; winnowing if needed |
| Watcher lag after a merge | An agent that merges the target branch and reads at once is matched against its index before the watcher catches up | Scenarios wait a second after `sync`; flush the agent's watcher when GitForge itself merges into a worktree |
| Dependencies not shown verbatim | Agent relies on summaries or earlier reasoning | Report coverage honestly; treat as a known limit |
| Proxy compatibility | Not every agent allows a custom endpoint | Verify in week 1; choose agents that do |
| Notice overload | Too many notices confuse agents | Notify only when the change touches what the agent saw; tune thresholds |
| Weave maturity | Young project; claim tools are experimental (exit codes, short names, unchecked release) | Pinned 0.7.1; `WeaveCoordinator` checks ownership and parses output; in-memory fallback |
| Scope | Project too big to finish | Release after every phase; two agents until phase 6 |
| Agents and coordination | Real models may not wait, may ignore a coordinator's instruction, or a coordinator may decide badly | Unattended instructions; deterministic fallbacks; every case's prompt saved; ignored instructions surface as merge conflicts or `incomplete` agents; measure with real runs |

---

## 14. Later: the research version

Not in scope for v1, but the design should not block it:

- OS-level read/write capture (`strace`, then eBPF) for agents that can't be proxied
- Formal comparison with published agent concurrency-control systems
- Workshop paper and arXiv preprint
