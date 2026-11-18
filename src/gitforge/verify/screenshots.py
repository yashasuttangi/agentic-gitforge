"""Before/after screenshots of a project's UI (DEVELOPMENT.md §8, phase 8).

The project says how to start its app in ``.gitforge/project.yaml``::

    ui:
      start: [python, -m, http.server, "{port}"]   # run in a clean copy of the code
      url: http://127.0.0.1:{port}                 # where it serves ({port}: picked free)
      ready: /                                     # polled until it answers (status < 500)
      pages: [/, /cart]                            # captured by default
      viewport: {width: 1280, height: 800}
      timeout: 30                                  # seconds to become ready

For a comparison, the app runs twice: from the base commit ("before") and from the issue
branch ("after"). Each page is captured in both with Playwright (headless Chromium), and the
two shots are diffed (``visual.py``). Needs the ``ui`` extra and
``playwright install chromium``.
"""

import contextlib
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx

from gitforge.config import ConfigError
from gitforge.verify.visual import VisualDiffUnavailable, visual_diff
from gitforge.workspace.git import export_tree

_UI_KEYS = {"start", "url", "ready", "pages", "viewport", "timeout"}


class AppError(RuntimeError):
    """The app could not be started or captured; the message is for the agent and the user."""


@dataclass(frozen=True)
class UiSettings:
    start: tuple[str, ...]
    url: str = "http://127.0.0.1:{port}"
    ready: str = "/"
    pages: tuple[str, ...] = ("/",)
    width: int = 1280
    height: int = 800
    timeout_s: float = 30.0

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "UiSettings":
        unknown = set(data) - _UI_KEYS
        if unknown:
            raise ConfigError(f"ui: unknown keys {sorted(unknown)}")
        start = data.get("start")
        if not isinstance(start, list) or not start or not all(isinstance(a, str) for a in start):
            raise ConfigError("ui.start must be a non-empty list of strings")
        pages = data.get("pages", ["/"])
        if not isinstance(pages, list) or not all(str(p).startswith("/") for p in pages):
            raise ConfigError("ui.pages must be a list of paths starting with /")
        viewport = dict(data.get("viewport") or {})
        return cls(
            start=tuple(start),
            url=str(data.get("url", cls.url)),
            ready=str(data.get("ready", cls.ready)),
            pages=tuple(str(p) for p in pages),
            width=int(viewport.get("width", cls.width)),
            height=int(viewport.get("height", cls.height)),
            timeout_s=float(data.get("timeout", cls.timeout_s)),
        )


@dataclass(frozen=True)
class Screenshot:
    page: str
    before: str  # file names inside the screenshots directory
    after: str
    diff: str
    ssim: float
    changed: float
    size_changed: bool
    reviewed: bool  # captured for (and returned to) the QA agent

    @property
    def files(self) -> tuple[str, str, str]:
        return self.before, self.after, self.diff


def page_slug(page: str) -> str:
    """``/`` -> ``index``; ``/cart?id=1`` -> ``cart-id-1``."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", page).strip("-").lower()
    return slug or "index"


@contextlib.contextmanager
def running_app(ui: UiSettings, tree: Path, log: Path) -> Iterator[str]:
    """Start the app in ``tree``; yield its base URL once it answers; stop it afterwards."""
    port = _free_port()
    command = [arg.replace("{port}", str(port)) for arg in ui.start]
    base = ui.url.replace("{port}", str(port)).rstrip("/")
    with log.open("ab") as out:
        try:
            process = subprocess.Popen(
                command, cwd=tree, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                env={**os.environ, "PORT": str(port)}, start_new_session=True,
            )  # fmt: skip
        except OSError as exc:
            raise AppError(f"could not start {command}: {exc}") from exc
    try:
        _wait_ready(process, base + ui.ready, ui.timeout_s, log)
        yield base
    finally:
        _stop(process)


def capture_pages(base: str, pages: Sequence[str], out: Path, suffix: str, ui: UiSettings) -> None:
    """Full-page screenshots of ``pages`` as ``<slug>-<suffix>.png`` in ``out``."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise AppError("screenshots need the ui extra: uv sync --extra ui") from exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": ui.width, "height": ui.height})
                for path in pages:
                    page.goto(base + path, wait_until="networkidle", timeout=ui.timeout_s * 1000)
                    page.screenshot(
                        path=str(out / f"{page_slug(path)}-{suffix}.png"), full_page=True
                    )
            finally:
                browser.close()
    except PlaywrightError as exc:
        hint = " (run: uv run playwright install chromium)" if "Executable" in str(exc) else ""
        raise AppError(f"screenshot failed: {str(exc).splitlines()[0]}{hint}") from exc


@dataclass
class ScreenshotService:
    """Captures and diffs pages of the app at two commits, for one issue run."""

    repo: Path
    ui: UiSettings
    before_ref: str
    after_ref: str
    out_dir: Path
    shots: dict[str, Screenshot] = field(default_factory=dict)
    _trees: Path | None = None

    def capture(
        self, pages: Sequence[str] | None = None, reviewed: bool = False
    ) -> list[Screenshot]:
        pages = list(dict.fromkeys(pages or self.ui.pages))
        bad = [p for p in pages if not p.startswith("/")]
        if bad:
            raise AppError(f"pages must be paths starting with /, not {bad}")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for suffix, ref in (("before", self.before_ref), ("after", self.after_ref)):
            tree = self._tree(suffix, ref)
            with running_app(self.ui, tree, self.out_dir / f"app-{suffix}.log") as base:
                capture_pages(base, pages, self.out_dir, suffix, self.ui)
        captured = []
        for page in pages:
            slug = page_slug(page)
            before, after, diff = (f"{slug}-{s}.png" for s in ("before", "after", "diff"))
            try:
                result = visual_diff(
                    self.out_dir / before, self.out_dir / after, self.out_dir / diff
                )
            except VisualDiffUnavailable as exc:
                raise AppError(str(exc)) from exc
            previous = self.shots.get(page)
            seen = reviewed or bool(previous and previous.reviewed)
            shot = Screenshot(
                page, before, after, diff, result.ssim, result.changed, result.size_changed, seen
            )
            self.shots[page] = shot
            captured.append(shot)
        return captured

    def mark_reviewed(self, pages: Sequence[str]) -> None:
        for page in pages:
            if page in self.shots:
                self.shots[page] = replace(self.shots[page], reviewed=True)

    def close(self) -> None:
        if self._trees is not None:
            shutil.rmtree(self._trees, ignore_errors=True)
            self._trees = None

    def _tree(self, name: str, ref: str) -> Path:
        if self._trees is None:
            self._trees = Path(tempfile.mkdtemp(prefix="gitforge-ui-"))
        tree = self._trees / name
        if not tree.exists():
            export_tree(self.repo, ref, tree)
        return tree


def _wait_ready(process: subprocess.Popen[bytes], url: str, timeout_s: float, log: Path) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AppError(f"the app exited with code {process.returncode}:\n{_tail(log)}")
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(url, timeout=2.0).status_code < 500:
                return
        time.sleep(0.2)
    raise AppError(f"the app did not answer {url} within {timeout_s:.0f}s:\n{_tail(log)}")


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the app and anything it started (its process group, where the OS has them)."""
    if process.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _tail(log: Path, lines: int = 20) -> str:
    text = log.read_text(errors="replace") if log.exists() else ""
    return "\n".join(text.splitlines()[-lines:])


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
