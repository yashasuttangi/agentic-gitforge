"""Watch agent worktrees for file changes, and the target branch for new commits.

Both report through callbacks on background threads. Bursts of file events (editors often
write a file several times) are debounced into one callback per path.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from gitforge.workspace.git import Git, GitError
from gitforge.workspace.tracker import is_tracked_source

log = logging.getLogger(__name__)

FileCallback = Callable[[str], None]  # repo-relative POSIX path
CommitCallback = Callable[[str, str], None]  # old commit, new commit


class WorktreeWatcher:
    """Calls ``on_change(relative_path)`` for Python files created, modified, moved or deleted."""

    def __init__(self, root: Path, on_change: FileCallback, debounce_s: float = 0.2) -> None:
        self.root = root.resolve()
        self._on_change = on_change
        self._debounce_s = debounce_s
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._observer = Observer()
        self._observer.schedule(_Handler(self._queue), str(self.root), recursive=True)

    def start(self) -> None:
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join()
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
        self.flush()

    def flush(self) -> None:
        """Deliver queued paths now."""
        with self._lock:
            paths, self._pending = sorted(self._pending), set()
            self._timer = None
        for path in paths:
            try:
                self._on_change(path)
            except Exception:
                log.exception("change handler failed for %s", path)

    def _queue(self, absolute: str) -> None:
        try:
            relative = Path(absolute).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return
        if not is_tracked_source(relative):
            return
        with self._lock:
            self._pending.add(relative)
            if self._timer is None:
                self._timer = threading.Timer(self._debounce_s, self.flush)
                self._timer.daemon = True
                self._timer.start()


class _Handler(FileSystemEventHandler):
    def __init__(self, queue: Callable[[str], None]) -> None:
        self._queue = queue

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory or event.event_type in ("opened", "closed", "closed_no_write"):
            return
        for path in (event.src_path, getattr(event, "dest_path", "")):
            if path:
                self._queue(path if isinstance(path, str) else path.decode())


class BranchMonitor:
    """Polls a branch and calls ``on_commit(old, new)`` whenever its head moves."""

    def __init__(
        self, repo: Path, branch: str, on_commit: CommitCallback, interval_s: float = 1.0
    ) -> None:
        self._git = Git(repo)
        self._ref = f"refs/heads/{branch}"
        self._on_commit = on_commit
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"monitor:{branch}")
        self.head = self._git.rev_parse(self._ref)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()

    def poll(self) -> None:
        """Check the branch once (also called by the background loop)."""
        try:
            head = self._git.rev_parse(self._ref)
        except GitError:
            log.exception("cannot read %s", self._ref)
            return
        if head != self.head:
            old, self.head = self.head, head
            try:
                self._on_commit(old, head)
            except Exception:
                log.exception("commit handler failed for %s..%s", old, head)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval_s):
            self.poll()
