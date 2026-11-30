# 0014: Desktop app: a Tauri window around the engine's own web UI

**Context.** Phase 9 packages GitForge as a desktop app for macOS, Linux and Windows: the
dashboard plus projects and issues (plans, approval, runs, evidence, pull requests),
installable without Python or Node.

**Decision.**
- **The UI lives in the engine.** `gitforge app` serves a small web app (TypeScript in
  `ui/app/`, built and committed like the dashboard) and a JSON API over projects, issues
  and jobs, plus each project's live dashboard at `/projects/<name>/dashboard/` (the
  dashboard now uses relative URLs). The desktop window shows exactly this, and it works in
  a browser too.
- **Tauri shell, engine as sidecar.** `desktop/` is a Tauri 2 app whose Rust side only
  manages the sidecar. It starts `gitforge app --port 0 --no-open --sidecar`, waits for the
  `GitForge app: <url>` line (printed once the server listens), navigates the window there,
  and on quit writes `quit` to the engine's stdin, killing it only after 15 s. The page
  needs no Tauri IPC, so it gets none.
- **Engine binary.** PyInstaller one-file build (`scripts/build_sidecar.py`), named by Rust
  target triple as Tauri expects. Package data (UIs, roles, the sample shop) is included;
  the optional `eval` and `ui` extras are excluded (about 20 MB). In the frozen binary,
  scripted agents launch through a hidden `gitforge scripted-agent` command (there is no
  `python -m`). The sidecar adopts the login shell's `PATH`, since GUI apps on macOS miss
  Homebrew.
- **Safety.** The API requires a per-launch token, which travels in the URL the window
  loads (`X-GitForge-Token`, or `?token=` for images), so other sites open in a browser cannot
  call it. Issue bodies and evidence are rendered from Markdown and sanitized with DOMPurify.
  Opening a pull request needs a second, explicit click and `confirm: true` in the request.
- **Jobs.** Planning, runs, pulls and PRs run as background jobs, one at a time per project.
  Their engine runs can be cancelled, so closing the app stops agents cleanly.
- **Builds.** `.github/workflows/desktop.yml` builds macOS (arm64, x86_64), Linux and Windows
  installers. Tags draft a release. Builds are unsigned unless signing secrets are set
  (Apple Developer ID with notarization; a Windows certificate via `TAURI_CONFIG`).

**Alternatives.** A native UI in Tauri's frontend calling the engine over IPC (two UIs to
keep in sync, and no browser mode). Electron (much larger). Embedding Python with PyO3
(complex builds per platform). A directory-style PyInstaller build (faster start, but many
files to sign).

**Consequences.** Building needs Rust, Node and uv. Only the macOS arm64 build was made and
smoke-tested locally; the other targets build in CI, which first runs when the repo is pushed
to GitHub. The sidecar starts in about a second (one-file unpacking). Screenshot
verification needs a source install.
