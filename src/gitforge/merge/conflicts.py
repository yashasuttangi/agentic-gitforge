"""Entity-level view of a conflicted merge, built from git's merge stages.

For each conflicted file, compare the base (stage 1), target (stage 2, "ours") and incoming
(stage 3, "theirs") versions entity by entity. Entities changed on both sides, differently,
are the same-entity conflicts the resolver needs to see.
"""

from dataclasses import dataclass, field

from gitforge.entities.parser import parse_source
from gitforge.entities.versions import entity_text
from gitforge.workspace.diff import entity_diff
from gitforge.workspace.git import Git


@dataclass(frozen=True)
class EntityConflict:
    entity_id: str
    base: str | None  # source text; None if the entity does not exist on that side
    ours: str | None  # target branch
    theirs: str | None  # incoming agent branch


@dataclass(frozen=True)
class FileConflict:
    path: str
    entities: list[EntityConflict] = field(default_factory=list)


def analyze_conflicts(git: Git, files: list[str] | tuple[str, ...]) -> list[FileConflict]:
    return [FileConflict(path, _entity_conflicts(git, path)) for path in files]


def render_conflicts(
    conflicts: list[FileConflict], ours_label: str = "target branch", theirs_label: str = "yours"
) -> str:
    """Human/agent-readable report with both entity diffs per conflict."""
    sections = []
    for file in conflicts:
        if not file.entities:
            sections.append(f"- {file.path}: conflicting lines outside any function or class")
            continue
        for conflict in file.entities:
            ours = entity_diff(conflict.entity_id, conflict.base, conflict.ours, "base", ours_label)
            theirs = entity_diff(
                conflict.entity_id, conflict.base, conflict.theirs, "base", theirs_label
            )
            sections.append(
                f"- `{conflict.entity_id}` was changed on both sides.\n"
                f"```diff\n{ours}```\n```diff\n{theirs}```"
            )
    return "\n".join(sections)


def _entity_conflicts(git: Git, path: str) -> list[EntityConflict]:
    base, ours, theirs = (_entities(git, stage, path) for stage in (1, 2, 3))
    conflicts = []
    for entity_id in sorted(base.keys() | ours.keys() | theirs.keys()):
        b, o, t = base.get(entity_id), ours.get(entity_id), theirs.get(entity_id)
        if o != b and t != b and o != t:
            conflicts.append(EntityConflict(entity_id, _text(b), _text(o), _text(t)))
    return conflicts


def _entities(git: Git, stage: int, path: str) -> dict[str, tuple[str, str]]:
    """entity id -> (version, source text) at one merge stage."""
    source = git.show_stage(stage, path)
    if source is None or not path.endswith(".py"):
        return {}
    return {r.id: (r.version, entity_text(r, source)) for r in parse_source(source, path)}


def _text(entry: tuple[str, str] | None) -> str | None:
    return entry[1] if entry else None
