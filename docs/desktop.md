# Desktop app

The desktop app is a [Tauri 2](https://tauri.app) window around the GitForge app server. The
engine ships inside it as a *sidecar*: a single binary built from this repo with PyInstaller.
On launch the window shows a splash page and starts `gitforge app --port 0 --no-open --sidecar`.
When the engine prints `GitForge app: <url>` (only once it is listening), the window loads that
URL. Quitting sends `quit` on the engine's stdin, so runs in progress stop their agents. If
the app crashes, stdin closes and the engine stops too.

The same UI runs without the desktop shell: `uv run gitforge app` opens it in a browser.

## Build locally

Needs [uv](https://docs.astral.sh/uv/), Node 22+, and Rust (`rustup`, stable). On Linux, also
install WebKitGTK: `libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf`.

```bash
uv sync
uv run python scripts/build_sidecar.py      # -> desktop/src-tauri/binaries/gitforge-<target>
cd desktop
npm ci
npm run build                               # -> src-tauri/target/release/bundle/
```

On macOS this produces `GitForge.app` and a `.dmg`. On Linux it produces `.deb`, `.rpm` and
`.AppImage`, and on Windows `.msi` and `.exe` (NSIS). `npm run dev` runs the shell without
bundling; it still needs the sidecar binary.

The sidecar leaves out the optional `eval` and `ui` extras to stay small (about 20 MB). Use a
source install (`uv sync --extra ui`) for screenshot verification and evaluation plots.

## Releases

`.github/workflows/desktop.yml` builds all four targets (macOS arm64 and x86_64, Linux x86_64,
Windows x86_64) on pull requests that touch the app. A `v*` tag also drafts a GitHub release
with the installers attached.

### Signing

Builds are unsigned until you add repository secrets. No code changes are needed:

| Platform | Secrets | Effect |
| --- | --- | --- |
| macOS | `APPLE_CERTIFICATE` (base64 `.p12`), `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY` | Signed with your Developer ID |
| macOS | plus `APPLE_ID`, `APPLE_PASSWORD` (app-specific password), `APPLE_TEAM_ID` | Also notarized |
| Windows | `WINDOWS_CERTIFICATE` (base64 `.pfx`), `WINDOWS_CERTIFICATE_PASSWORD` | Signed and timestamped |

Unsigned macOS builds need a right-click and **Open** the first time; Windows shows a
SmartScreen prompt.

## Notes

- GUI apps on macOS start with a minimal `PATH`. The engine takes `PATH` from your login shell,
  so `git`, `gh`, `weave` and `claude` installed with Homebrew are found.
- The app API needs a per-launch token, which is part of the URL the window loads, so other web
  pages cannot drive it. Dashboards are read-only.
- The app icon is drawn by `scripts/make_icon.py`. After changing it, regenerate the platform
  icons with `cd desktop && npx tauri icon app-icon.png`.
