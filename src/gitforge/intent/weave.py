"""Weave-backed coordinator (docs/decisions/0008-claims-via-gitforge-mcp.md).

Wraps the Weave CLI's experimental claim commands, run in the main repo so every agent
shares one claim store. Weave quirks handled here (Weave 0.7.1):

- a rejected claim still exits 0, so results are parsed from the output;
- entities are claimed by short name (``add_item``), not qualname (``Cart.add_item``);
- ``release`` by a non-owner prints success but changes nothing, so ownership is checked first;
- ``status`` is read per file.
"""

import logging
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from gitforge.entities.models import split_entity_id

log = logging.getLogger(__name__)

PINNED_WEAVE_VERSION = "0.7.1"

# "  • function `calculate_price` v0 [claimed by dev-1]"
_STATUS_LINE = re.compile(r"`(?P<name>[^`]+)`\s+v\d+(?:\s+\[claimed by (?P<agent>[^\]]+)\])?")


class WeaveError(RuntimeError):
    pass


@dataclass(frozen=True)
class ClaimOutput:
    acquired: bool
    holder: str | None  # who holds it when not acquired


def parse_claim_output(output: str) -> ClaimOutput:
    """Interpret ``weave experimental claim`` output."""
    if "already claimed by you" in output or "✓" in output:
        return ClaimOutput(acquired=True, holder=None)
    match = re.search(r"already claimed by '([^']+)'", output)
    if match:
        return ClaimOutput(acquired=False, holder=match.group(1))
    raise WeaveError(f"unexpected weave claim output: {output.strip()!r}")


def parse_status(output: str) -> dict[str, set[str]]:
    """Map short entity name -> claim holders from ``weave experimental status --file``."""
    holders: dict[str, set[str]] = {}
    for line in output.splitlines():
        match = _STATUS_LINE.search(line)
        if match:
            agents = holders.setdefault(match.group("name"), set())
            if match.group("agent"):
                agents.add(match.group("agent"))
    return holders


def weave_version(weave: str = "weave") -> str | None:
    """Installed Weave version, or ``None`` if Weave is not installed."""
    if shutil.which(weave) is None:
        return None
    result = subprocess.run([weave, "--version"], capture_output=True, text=True, check=False)
    return result.stdout.strip().removeprefix("weave ").strip() or None


def require_weave(weave: str = "weave") -> str:
    """Return the Weave version; raise if missing, warn if it differs from the pinned one."""
    version = weave_version(weave)
    if version is None:
        raise WeaveError(
            f"Weave not found ({weave!r}). Install {PINNED_WEAVE_VERSION}: brew install weave"
        )
    if version != PINNED_WEAVE_VERSION:
        log.warning("Weave %s found; GitForge is tested with %s", version, PINNED_WEAVE_VERSION)
    return version


def setup_repo(repo: Path, weave: str = "weave") -> str:
    """Configure Weave as the repo's merge driver without touching tracked files."""
    result = subprocess.run(
        [weave, "setup", "--local"], cwd=repo, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise WeaveError(f"weave setup failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


class WeaveCoordinator:
    def __init__(self, repo: Path, weave: str = "weave") -> None:
        self.repo = repo.resolve()
        self.weave = weave
        self._known: set[str] = set()  # entity ids ever claimed through this coordinator
        self._lock = threading.Lock()

    def claim(self, agent_id: str, entity_id: str) -> bool:
        file, name = self._target(entity_id)
        with self._lock:
            self._known.add(entity_id)
            output = self._run("claim", agent_id, file, name)
        return parse_claim_output(output).acquired

    def release(self, agent_id: str, entity_id: str) -> None:
        file, name = self._target(entity_id)
        with self._lock:
            if agent_id in self._holders(file, name):
                self._run("release", agent_id, file, name)

    def holders(self, entity_id: str) -> set[str]:
        file, name = self._target(entity_id)
        with self._lock:
            return self._holders(file, name)

    def claims_of(self, agent_id: str) -> set[str]:
        with self._lock:
            known = sorted(self._known)
        return {e for e in known if agent_id in self.holders(e)}

    # --- internals ------------------------------------------------------------

    @staticmethod
    def _target(entity_id: str) -> tuple[str, str]:
        file, qualname = split_entity_id(entity_id)
        return file, qualname.rsplit(".", 1)[-1]  # Weave uses short names

    def _holders(self, file: str, name: str) -> set[str]:
        return parse_status(self._run("status", "--file", file)).get(name, set())

    def _run(self, *args: str) -> str:
        result = subprocess.run(
            [self.weave, "experimental", *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=False,
        )
        output = result.stdout + result.stderr
        if result.returncode != 0:
            raise WeaveError(f"weave experimental {' '.join(args)} failed: {output.strip()}")
        return output


def is_repo_configured(repo: Path) -> bool:
    """True if ``git merge`` in ``repo`` uses Weave for Python files (``gitforge init`` done)."""
    driver = subprocess.run(
        ["git", "config", "--get", "merge.weave.driver"],
        cwd=repo, capture_output=True, text=True, check=False,
    )  # fmt: skip
    attr = subprocess.run(
        ["git", "check-attr", "merge", "--", "probe.py"],
        cwd=repo, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return bool(driver.stdout.strip()) and attr.stdout.strip().endswith(": merge: weave")
