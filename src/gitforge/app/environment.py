"""Running as the desktop app's sidecar: a frozen binary started by a GUI app.

GUI apps on macOS (and some Linux desktops) start with a minimal ``PATH`` that misses
Homebrew and similar locations, so git, gh, weave and agent CLIs would not be found. The
sidecar takes ``PATH`` from the user's login shell instead.
"""

import os
import subprocess
import sys
import threading
from collections.abc import Callable

FROZEN = bool(getattr(sys, "frozen", False))
"""True inside the PyInstaller binary (``sys.executable`` is then GitForge itself)."""


def login_shell_path(shell: str | None = None, timeout_s: float = 5.0) -> str | None:
    """``PATH`` as the user's login shell sets it, or ``None`` if it cannot be read."""
    shell = shell or os.environ.get("SHELL") or "/bin/zsh"
    marker = "__GITFORGE_PATH__"
    try:
        result = subprocess.run(
            [shell, "-l", "-c", f'printf "{marker}%s{marker}" "$PATH"'],
            capture_output=True, text=True, timeout=timeout_s, check=False,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = result.stdout.split(marker)
    return parts[1] if len(parts) >= 3 and parts[1] else None


def adopt_login_path() -> None:
    """Merge the login shell's ``PATH`` in front of the current one (desktop sidecar only)."""
    if sys.platform == "win32":
        return  # GUI apps on Windows inherit the user's PATH
    shell_path = login_shell_path()
    if shell_path:
        current = os.environ.get("PATH", "")
        merged = dict.fromkeys([*shell_path.split(os.pathsep), *current.split(os.pathsep)])
        os.environ["PATH"] = os.pathsep.join(p for p in merged if p)


def watch_stdin(on_quit: Callable[[], None]) -> None:
    """Call ``on_quit`` when the desktop app asks the sidecar to stop: a ``quit`` line on
    stdin (a clean shutdown: runs in progress stop their agents) or stdin closing (the app
    crashed). This works on every OS, unlike signals or polling a parent pid."""

    def watch() -> None:
        for line in sys.stdin:
            if line.strip() == "quit":
                break
        on_quit()

    threading.Thread(target=watch, daemon=True, name="stdin-watch").start()
