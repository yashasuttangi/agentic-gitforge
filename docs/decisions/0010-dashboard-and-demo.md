# 0010: Dashboard from the event log, TypeScript UI, packaged demo

**Context.** Phase 5 adds a live dashboard (the agents ↔ entities graph and the merge queue) and
a README quick start that a new user can follow alone. The dashboard must only consume events
(DEVELOPMENT.md §12), and it will become the Tauri app's UI in phase 9.

**Decision.**
- **Event log.** The recorder also writes every event as JSON to an `events` table
  (migration 4). The dashboard server reads the database read-only and streams a run's events
  over a WebSocket (`/ws?run=<id|latest>&after=<id>`). Following live and replaying are the same
  code. `gitforge run` serves the dashboard alongside the run (port 8790).
  `gitforge dashboard --repo .` follows or replays any run from another process. With `latest`,
  the stream switches to a newer run when one starts.
- **UI.** TypeScript sources live in `ui/dashboard/` and are bundled by esbuild, with
  Cytoscape.js included, into `src/gitforge/dashboard/static/app.js`. The bundle is **committed**,
  so Python users never need Node, and CI checks it is up to date. UI state comes only from
  folding events (`state.ts`, unit-tested with `node --test`). The graph uses a deterministic
  layout: agents in one column, entities in one column per file. That stays readable and stable
  as links appear and disappear. Colors are CSS tokens with a dark-mode variant.
- **Embedded servers and signals.** The proxy and dashboard run as uvicorn servers inside
  GitForge's event loop, with uvicorn's own signal capture turned off. Ctrl+C (and SIGTERM) cancel
  the run, so its cleanup terminates agents, stops the servers and releases claims. Open dashboard
  tabs do not hold up shutdown: the stream notices the connection closing, and shutdown has a
  3-second limit.
- **Demo.** The sample shop moved from `tests/fixtures/` into the package
  (`src/gitforge/demo/sample_repo`), the single copy used by tests and the demo.
  `gitforge demo` creates `./gitforge-demo` (marked, so `--force` only replaces its own
  directories). It commits the shop to a new git repo, configures Weave when available
  (otherwise plain git and in-memory claims), and runs a paced three-agent scenario at $0 with
  the dashboard.
- **GIF.** `scripts/record_demo.py` records the README GIF with Playwright (headless Chromium).
  It uses one palette built from all frames, so amber and red survive quantization.

**Alternatives.** Plain JS without a build step (no type checking for the UI). A live-only
dashboard on the in-process bus (no replay, tied to one process). A force-directed layout (it
jumped around and overlapped nodes as the graph changed). Running the demo from a clone only
(it would not work after a package install).

**Consequences.** Changing the UI needs Node (`npm ci` in `ui/dashboard`), and the built bundle
(about 450 KB) is checked into git. The `events` table grows with every run, and no pruning is
built yet. The demo needs pytest for its test gate.
