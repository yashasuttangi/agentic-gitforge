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
| **Intent** | What is each agent about to change? | Weave claims (via `weave-mcp`) |
| **Merge** | How do parallel changes combine? | Weave merge driver; resolver agent for same-entity conflicts |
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
│        ├──► Intent (Weave claims)          ──► claimed entities per agent                                         │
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
| Merge + claims | Weave CLI, `weave-mcp` | Pin a version; wrap behind our own interfaces |
| Store | SQLite (`sqlite3` or SQLModel) | One file per project |
| Agents | Aider or mini-swe-agent first | Must support a custom API base URL |
| UI verification | Playwright (Python), scikit-image | Phase 8 |
| Dashboard | FastAPI WebSocket + HTML/TS, Cytoscape.js or D3 | Graph of agents ↔ entities |
| Desktop | Tauri, engine as a sidecar binary (PyInstaller) | Phase 9 |
| Tooling | `uv`, `ruff`, `mypy`, `pytest`, `hypothesis`, `typer` | |

---

## 5. Repository layout

```
gitforge/
├── DEVELOPMENT.md              # this file
├── README.md                   # user-facing quick start
├── pyproject.toml
├── src/gitforge/
│   ├── cli.py                  # typer entry point: gitforge init / run / dashboard / eval
│   ├── config.py               # project + agent role config loading
│   ├── store/
│   │   ├── db.py               # connection, migrations
│   │   └── models.py           # table definitions
│   ├── events/
│   │   └── bus.py              # typed events, pub/sub
│   ├── entities/
│   │   └── parser.py           # tree-sitter: file -> entities with byte ranges
│   ├── perception/
│   │   ├── fingerprint.py      # line normalization + hashing (winnowing later)
│   │   ├── index.py            # line-hash -> entity index, incremental updates
│   │   └── matcher.py          # prompt -> entities in context
│   ├── proxy/
│   │   ├── app.py              # FastAPI proxy, request/response logging
│   │   ├── providers/          # one adapter per API format
│   │   └── inject.py           # add stale-context notices to outgoing requests
│   ├── workspace/
│   │   ├── worktrees.py        # create/remove worktrees per agent
│   │   ├── watcher.py          # file changes -> changed entities
│   │   └── diff.py             # entity-level diffs for notices
│   ├── intent/
│   │   ├── coordinator.py      # Coordinator protocol
│   │   └── weave.py            # Weave-backed implementation
│   ├── staleness/
│   │   └── engine.py           # predicted / detected events
│   ├── merge/
│   │   ├── engine.py           # MergeEngine protocol + Weave implementation
│   │   ├── queue.py            # one-at-a-time merge queue
│   │   └── resolver.py         # resolver agent for same-entity conflicts
│   ├── verify/
│   │   ├── tests.py            # run target repo's tests
│   │   └── screenshots.py      # Playwright before/after (phase 8)
│   ├── agents/
│   │   ├── runner.py           # launch agents with proxy env + worktree
│   │   └── roles/              # built-in role configs (YAML)
│   └── dashboard/
│       ├── server.py           # WebSocket event stream
│       └── static/             # UI
├── eval/
│   ├── scenarios/              # scripted collision scenarios
│   ├── run.py
│   └── analyze.py
├── tests/
│   ├── fixtures/sample_repo/   # small Python repo used throughout development
│   └── ...
└── docs/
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
Entities an agent has declared it will modify (via Weave).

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
Deduplicate: notify once per (agent, entity, new version).

### Tables (SQLite)

```
agents(id, role, worktree_path, base_commit, status)
tasks(id, issue_id, agent_id, intent_text, status)
entities(id, file, qualname, kind, start_byte, end_byte, version, commit)
line_index(line_hash, entity_id)
model_calls(id, agent_id, ts, request_path, response_path, tokens_in, tokens_out, cost)
context_entities(call_id, entity_id, version)
claims(agent_id, entity_id, ts, released_ts)
changes(agent_id, entity_id, old_version, new_version, ts)
staleness_events(id, kind, agent_id, entity_id, cause_agent_id, ts, notified)
merges(id, agent_id, status, test_result, ts)
```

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
- [ ] Proxy forwards requests for one API format, including streaming
- [ ] Every request/response logged to JSONL with token counts
- [ ] tree-sitter parser extracts entities with byte ranges from the sample repo
- [ ] Line fingerprint index (skip trivial lines below a length threshold)
- [ ] Matcher returns entities present in a prompt
- [ ] CLI: `gitforge inspect <log>` prints entities seen per call

**Done when:** for a recorded session, the reported context set matches a hand-checked list on at least 3 sessions.
**Checkpoint post:** "I used plagiarism detection to see what my AI agent saw."

### Phase 2 — Parallel agents and staleness (weeks 4–5)
- [ ] Agent runner creates one worktree per agent and launches it with the proxy URL
- [ ] Watcher maps file changes to changed entities
- [ ] Staleness engine emits *pending* and *confirmed* events
- [ ] Notice injection into the next outgoing request
- [ ] Deduplication of notices

**Done when:** a scripted two-agent collision produces a notice, and the second agent's next call contains it.
**Checkpoint:** short clip of an agent changing course after a notice.

### Phase 3 — Weave intent (weeks 6–7)
- [ ] `gitforge init` runs Weave setup on the target repo
- [ ] Agents connect to `weave-mcp` and claim entities
- [ ] Claims stored and shown; *predicted* events fire on claim/context overlap
- [ ] Coordinator protocol implemented by both Weave and an in-memory fake

**Done when:** a predicted warning fires before the conflicting write happens in a scripted scenario.
**Checkpoint post:** "Warning AI agents about conflicts before they happen."

### Phase 4 — Merge and verify (weeks 8–9)
- [ ] Merge queue: one agent branch at a time into the target branch
- [ ] Weave merge, then run the target repo's tests
- [ ] On failure: reject, send failure output back to the agent, re-queue
- [ ] Same-entity conflicts routed to the resolver agent (both intents + both diffs)

**Done when:** a deliberately broken merge is rejected and the responsible agent receives the failure.
**Checkpoint:** end-to-end pipeline demo.

### Phase 5 — Dashboard and v1.0 (week 10)
- [ ] Live graph: agents, entities, claim edges (solid), context edges (dashed), amber/red states
- [ ] Merge queue panel
- [ ] README with GIF and three-command quick start

**Done when:** a new user can run the demo scenario from the README alone.
**Checkpoint:** launch post with the demo video.

### Phase 6 — Evaluation (weeks 11–12)
- [ ] 5–10 scripted collision scenarios on the sample repo (and one real repo)
- [ ] Configurations: none / Weave only / Weave + perception / all layers
- [ ] Metrics: conflicts caught per stage, broken merges, wasted agent work, tokens and cost
- [ ] Matching precision/recall against hand-labeled context sets

**Done when:** results table and plots are reproducible with `gitforge eval run`.
**Checkpoint post:** results with real numbers.

### Phase 7 — Forge shell (weeks 13–16)
- [ ] Projects from a GitHub repo URL
- [ ] Issues → acceptance criteria (human-approved) → tasks
- [ ] Built-in roles (dev, QA, resolver) + custom roles from YAML
- [ ] Open a PR with an evidence report

### Phase 8 — UI verification (weeks 17–18)
- [ ] QA agent launches the app, takes before/after screenshots with Playwright
- [ ] Visual diff + model check against acceptance criteria
- [ ] Screenshots attached to the PR

### Phase 9 — Desktop app (weeks 19–21)
- [ ] Tauri shell around the dashboard
- [ ] Engine bundled as a sidecar binary
- [ ] Installers for macOS, Linux, Windows

---

## 9. Week 1 checklist

Do these before writing much code. Each one can change the design.

- [ ] Confirm the chosen agent CLI supports a custom API base URL (this is how the proxy works)
- [ ] Confirm which API format it uses, and build that provider adapter first
- [ ] Confirm the agent can use MCP servers (needed for Weave claims in phase 3)
- [ ] Install Weave; check which claim tools `weave-mcp` exposes and how `weave setup` configures a repo
- [ ] Check Weave's license file in the repo and pin a version
- [ ] Create the API account, **set a hard monthly spending cap**, choose a cheap fast model for development
- [ ] Create `tests/fixtures/sample_repo/`: a small Python project with ~10–20 functions and real tests
- [ ] Set up `uv`, `ruff`, `mypy`, `pytest`, pre-commit, CI on GitHub Actions

---

## 10. Testing strategy

- **Unit tests** for parser, fingerprinting, matcher, staleness rules, using fixtures, no network.
- **Property-based tests (Hypothesis)** for the staleness engine: generate random interleavings of reads, claims, and writes across agents; assert no stale dependency is ever missed and no notice is duplicated.
- **Scripted fake agents**: small Python scripts that send canned prompts through the proxy and edit files in known ways. Most integration tests use these, so they cost $0 and are deterministic.
- **Replay tests**: run perception over recorded real logs and compare against stored expected context sets.
- **Real-agent smoke tests**: a small number, run manually or nightly, under the spending cap.

---

## 11. Cost controls

- Hard spending cap on the API account, set before the first run.
- Cheap model for all development; stronger model only for final evaluation runs, if at all.
- Prefer fake agents and replayed logs; call real models only when behavior must be real.
- Log tokens and cost per model call; show running cost on the dashboard.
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
| Prompt matching accuracy | Agents see truncated or reformatted code | Measure precision/recall; upgrade to winnowing if needed |
| Dependencies not shown verbatim | Agent relies on summaries or earlier reasoning | Report coverage honestly; treat as a known limit |
| Proxy compatibility | Not every agent allows a custom endpoint | Verify in week 1; choose agents that do |
| Notice overload | Too many notices confuse agents | Notify only when the change touches what the agent saw; tune thresholds |
| Weave maturity | Young project, behavior may change | Pin version; keep the protocol boundary; fallback implementations |
| Scope | Project too big to finish | Release after every phase; two agents until phase 6 |

---

## 14. Later: the research version

Not in scope for v1, but the design should not block it:

- OS-level read/write capture (`strace`, then eBPF) for agents that can't be proxied
- Formal comparison with published agent concurrency-control systems
- Workshop paper and arXiv preprint
