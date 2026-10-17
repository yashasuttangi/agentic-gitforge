"""Per-agent perception: one fingerprint index per agent worktree.

An agent's context versions are the versions in *its own* worktree, which is where the code
it was shown came from.
"""

import threading
from pathlib import Path

from gitforge.config import PerceptionSettings
from gitforge.entities.models import EntityRecord
from gitforge.entities.parser import iter_python_files
from gitforge.entities.versions import VersionStore
from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import EntityMatch, LineMatcher


class PerceptionService:
    def __init__(
        self, settings: PerceptionSettings | None = None, versions: VersionStore | None = None
    ) -> None:
        self.settings = settings or PerceptionSettings()
        self.versions = versions or VersionStore()
        self._roots: dict[str, Path] = {}
        self._matchers: dict[str, LineMatcher] = {}
        self._lock = threading.Lock()

    def add_agent(self, agent_id: str, worktree: Path) -> None:
        """Index every Python file in ``worktree`` for ``agent_id``."""
        index = FingerprintIndex(self.settings.min_line_length)
        matcher = LineMatcher(index, self.settings.min_hits, self.settings.min_coverage)
        with self._lock:
            self._roots[agent_id] = worktree
            self._matchers[agent_id] = matcher
            for path in iter_python_files(worktree):
                self._index(agent_id, path.relative_to(worktree).as_posix())

    def update_file(self, agent_id: str, file: str) -> None:
        """Re-index one repo-relative file of ``agent_id``'s worktree (missing = removed)."""
        with self._lock:
            self._index(agent_id, file)

    def root(self, agent_id: str) -> Path:
        return self._roots[agent_id]

    def entities_in(self, agent_id: str, file: str) -> list[EntityRecord]:
        with self._lock:
            return self._matchers[agent_id].index.entities_in(file)

    def match(self, agent_id: str, prompt_text: str) -> list[EntityMatch]:
        with self._lock:
            return self._matchers[agent_id].match(prompt_text)

    def context(self, agent_id: str, prompt_text: str) -> dict[str, str]:
        """Context set of a prompt: entity id -> version in the agent's worktree."""
        return {m.entity.id: m.entity.version for m in self.match(agent_id, prompt_text)}

    def _index(self, agent_id: str, file: str) -> None:
        path = self._roots[agent_id] / file
        index = self._matchers[agent_id].index
        if not path.is_file():
            index.remove_file(file)
            return
        source = path.read_bytes()
        records = index.update_file(file, source)
        self.versions.add(records, source)
