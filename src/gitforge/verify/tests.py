"""Run the target repo's tests (DEVELOPMENT.md §7, ``Verifier``)."""

import os
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gitforge.workspace.git import export_tree

DEFAULT_TEST_COMMAND = ("python", "-m", "pytest", "-q")
OUTPUT_TAIL_LINES = 60
"""Lines of test output kept for reports and agent feedback."""


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    returncode: int | None  # None: timed out or could not start
    output: str  # tail of combined stdout/stderr
    duration_ms: int


class Verifier(Protocol):
    def verify(self, worktree_path: str) -> VerificationResult: ...


class CommandVerifier:
    """Runs a test command in the worktree; exit code 0 means the merge works."""

    def __init__(self, command: Sequence[str] = DEFAULT_TEST_COMMAND, timeout_s: float = 600):
        self.command = list(command)
        self.timeout_s = timeout_s

    def verify(self, worktree_path: str) -> VerificationResult:
        started = time.monotonic()
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}  # keep worktrees free of caches
        try:
            result = subprocess.run(
                self.command,
                cwd=Path(worktree_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            output = _text(exc.stdout) + _text(exc.stderr)
            output += f"\n[timed out after {self.timeout_s:.0f}s]"
            return VerificationResult(False, None, tail(output), _ms(started))
        except OSError as exc:
            message = f"could not run {self.command}: {exc}"
            return VerificationResult(False, None, message, _ms(started))
        output = tail(result.stdout + result.stderr)
        return VerificationResult(result.returncode == 0, result.returncode, output, _ms(started))


def verify_ref(repo: Path, ref: str, verifier: Verifier) -> VerificationResult:
    """Run ``verifier`` on a clean copy of ``ref`` (no worktree, no history)."""
    with tempfile.TemporaryDirectory(prefix="gitforge-verify-") as tmp:
        tree = Path(tmp) / "tree"
        export_tree(repo, ref, tree)
        return verifier.verify(str(tree))


def tail(text: str, lines: int = OUTPUT_TAIL_LINES) -> str:
    kept = text.rstrip().splitlines()[-lines:]
    return "\n".join(kept)


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
