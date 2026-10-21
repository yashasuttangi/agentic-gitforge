"""Changed entities per agent: entities whose version in the agent's worktree differs from
the base commit the agent started from (DEVELOPMENT.md §6, "Changes").

The tracker is driven by file paths (from the watcher, or a full ``scan``) and reports only
*deltas*: entities that became changed, changed again, or were reverted to base.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

from gitforge.entities.models import EntityRecord
from gitforge.entities.parser import IGNORED_DIRS, parse_source
from gitforge.entities.versions import VersionStore
from gitforge.workspace.git import Git


@dataclass(frozen=True)
class EntityChange:
    agent_id: str
    entity_id: str
    file: str
    base_version: str | None  # None: entity added
    new_version: str | None  # None: entity deleted; == base_version: reverted

    @property
    def reverted(self) -> bool:
        return self.base_version == self.new_version


@dataclass
class _AgentState:
    worktree: Path
    base_commit: str
    git: Git
    # entity id -> (file, base version, current version), only for changed entities
    changed: dict[str, tuple[str, str | None, str | None]]


def is_tracked_source(path: str) -> bool:
    """True for Python files outside ignored directories."""
    parts = Path(path).parts
    return path.endswith(".py") and not IGNORED_DIRS.intersection(parts[:-1])


def entity_changes_between(
    git: Git, old: str, new: str, versions: VersionStore | None = None
) -> dict[str, tuple[str | None, str | None]]:
    """Entities whose version differs between two commits: id -> (old version, new version)."""
    changes: dict[str, tuple[str | None, str | None]] = {}
    for file in filter(is_tracked_source, git.changed_files(old, new)):
        before = _commit_versions(git, old, file, versions)
        after = _commit_versions(git, new, file, versions)
        for entity_id in sorted(before.keys() | after.keys()):
            if before.get(entity_id) != after.get(entity_id):
                changes[entity_id] = (before.get(entity_id), after.get(entity_id))
    return changes


def _commit_versions(
    git: Git, commit: str, file: str, versions: VersionStore | None
) -> dict[str, str]:
    source = git.show_file(commit, file)
    if source is None:
        return {}
    records = parse_source(source, file)
    if versions is not None:
        versions.add(records, source)
    return {r.id: r.version for r in records}


class ChangeTracker:
    def __init__(self, versions: VersionStore | None = None) -> None:
        self.versions = versions or VersionStore()
        self._agents: dict[str, _AgentState] = {}
        self._base_cache: dict[tuple[str, str], dict[str, str]] = {}
        self._lock = threading.Lock()

    def add_agent(self, agent_id: str, worktree: Path, base_commit: str) -> None:
        with self._lock:
            self._agents[agent_id] = _AgentState(worktree, base_commit, Git(worktree), {})

    def changes_of(self, agent_id: str) -> dict[str, str | None]:
        """Currently changed entities of ``agent_id``: entity id -> current version."""
        with self._lock:
            return {e: cur for e, (_, _, cur) in self._agents[agent_id].changed.items()}

    def update_file(self, agent_id: str, file: str) -> list[EntityChange]:
        """Re-examine one repo-relative ``file`` in the agent's worktree."""
        if not is_tracked_source(file):
            return []
        with self._lock:
            state = self._agents[agent_id]
            base = self._base_versions(state, file)
            current = self._current_versions(state, file)
            return self._apply(agent_id, state, file, base, current)

    def scan(self, agent_id: str) -> list[EntityChange]:
        """Re-examine every file that differs from base (and every file seen changed before)."""
        with self._lock:
            state = self._agents[agent_id]
            files = set(state.git.dirty_files(state.base_commit))
            files |= {file for file, _, _ in state.changed.values()}
        changes: list[EntityChange] = []
        for file in sorted(files):
            changes += self.update_file(agent_id, file)
        return changes

    # --- internals (call with the lock held) --------------------------------

    def _base_versions(self, state: _AgentState, file: str) -> dict[str, str]:
        key = (state.base_commit, file)
        if key not in self._base_cache:
            source = state.git.show_file(state.base_commit, file)
            self._base_cache[key] = self._versions(source, file)
        return self._base_cache[key]

    def _current_versions(self, state: _AgentState, file: str) -> dict[str, str]:
        path = state.worktree / file
        return self._versions(path.read_bytes() if path.is_file() else None, file)

    def _versions(self, source: bytes | None, file: str) -> dict[str, str]:
        if source is None:
            return {}
        records: list[EntityRecord] = parse_source(source, file)
        self.versions.add(records, source)
        return {r.id: r.version for r in records}

    def _apply(
        self,
        agent_id: str,
        state: _AgentState,
        file: str,
        base: dict[str, str],
        current: dict[str, str],
    ) -> list[EntityChange]:
        previous = {e: cur for e, (f, _, cur) in state.changed.items() if f == file}
        deltas = []
        for entity_id in sorted(base.keys() | current.keys() | previous.keys()):
            base_version, new_version = base.get(entity_id), current.get(entity_id)
            was_changed = entity_id in previous
            if base_version != new_version:
                if was_changed and previous[entity_id] == new_version:
                    continue  # no news
                state.changed[entity_id] = (file, base_version, new_version)
            elif was_changed:
                del state.changed[entity_id]  # reverted to base
            else:
                continue
            deltas.append(EntityChange(agent_id, entity_id, file, base_version, new_version))
        return deltas
