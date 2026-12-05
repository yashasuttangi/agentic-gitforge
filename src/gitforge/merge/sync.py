"""Bring landed work into an agent's worktree, and compare entities across the branches.

When a waiting agent is handed a claim, GitForge merges the target branch into its worktree
so it edits the version the previous holder landed, not the one it started from.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from gitforge.entities.models import split_entity_id
from gitforge.entities.parser import parse_source
from gitforge.merge.submit import CACHE_EXCLUDES, agent_identity
from gitforge.workspace.diff import entity_diff
from gitforge.workspace.git import Git


class SyncStatus(StrEnum):
    UP_TO_DATE = "up_to_date"
    MERGED = "merged"
    CONFLICT = "conflict"  # merged with conflict markers left in ``files``
    FAILED = "failed"  # merge refused; the worktree is unchanged


@dataclass(frozen=True)
class SyncResult:
    status: SyncStatus
    before: str  # the agent's HEAD before the merge (after saving its work in progress)
    after: str
    files: list[str] = field(default_factory=list)  # conflicted files
    output: str = ""


def update_from_target(worktree: Path, agent_id: str, target_branch: str) -> SyncResult:
    """Merge ``target_branch`` into the agent's worktree. Uncommitted work is committed first
    (as the agent), so the merge never discards it. Conflicts are left for the agent."""
    git = Git(worktree)
    name, email = agent_identity(agent_id)
    identity = ("-c", f"user.name={name}", "-c", f"user.email={email}")
    head = git.rev_parse("HEAD")
    if git.is_ancestor(target_branch, head):
        return SyncResult(SyncStatus.UP_TO_DATE, head, head)
    git.run("add", "--all", "--", ".", *CACHE_EXCLUDES)
    if git.try_run("diff", "--cached", "--quiet")[0] != 0:
        message = f"Work in progress by {agent_id} (saved before updating from {target_branch})"
        git.run(*identity, "commit", "--quiet", "-m", message)
    before = git.rev_parse("HEAD")
    code, output = git.try_run(*identity, "merge", "--no-edit", target_branch)
    if code == 0:
        return SyncResult(SyncStatus.MERGED, before, git.rev_parse("HEAD"), output=output)
    conflicted = [f for f in git.run("diff", "--name-only", "--diff-filter=U").splitlines() if f]
    if conflicted:
        return SyncResult(SyncStatus.CONFLICT, before, before, conflicted, output)
    git.try_run("merge", "--abort")
    return SyncResult(SyncStatus.FAILED, before, before, output=output)


def entity_source(source: bytes | None, entity_id: str) -> str | None:
    """The source text of ``entity_id`` in a file's contents, or ``None`` if absent."""
    if source is None:
        return None
    file, _ = split_entity_id(entity_id)
    for record in parse_source(source, file):
        if record.id == entity_id:
            return source[record.start_byte : record.end_byte].decode(errors="replace")
    return None


def entity_at(git: Git, ref: str, entity_id: str) -> str | None:
    """``entity_id``'s source at commit or branch ``ref``."""
    return entity_source(git.show_file(ref, split_entity_id(entity_id)[0]), entity_id)


def entity_in_worktree(worktree: Path, entity_id: str) -> str | None:
    path = worktree / split_entity_id(entity_id)[0]
    return entity_source(path.read_bytes() if path.is_file() else None, entity_id)


def has_unlanded_change(
    worktree: Path, base_commit: str, target_branch: str, entity_id: str
) -> bool:
    """True if the worktree's ``entity_id`` differs from both the agent's starting point and
    the target branch: the agent changed it, and that change has not landed."""
    current = entity_in_worktree(worktree, entity_id)
    git = Git(worktree)
    if current == entity_at(git, base_commit, entity_id):
        return False
    return current != entity_at(git, target_branch, entity_id)


def describe_update(sync: SyncResult, worktree: Path, entity_id: str, target_branch: str) -> str:
    """What a waiter is told about its workspace after it was handed ``entity_id``."""
    git = Git(worktree)
    if sync.status is SyncStatus.UP_TO_DATE:
        return f"Your workspace already has the latest {target_branch}."
    if sync.status is SyncStatus.FAILED:
        return (
            f"GitForge could not merge {target_branch} into your workspace:\n{sync.output.strip()}"
            f"\nYour submission will be merged with the latest {target_branch} instead."
        )
    old = entity_at(git, sync.before, entity_id)
    new = entity_at(git, target_branch, entity_id)
    text = f"Your workspace has been updated: {target_branch} was merged into it."
    if sync.status is SyncStatus.CONFLICT:
        text += (
            f" The merge left conflict markers in {', '.join(sync.files)}. Resolve them first, "
            "keeping both intents."
        )
    if old == new:
        return text + f" `{entity_id}` itself did not change."
    diff = entity_diff(entity_id, old, new, "your copy", target_branch)
    return text + f" `{entity_id}` changed while you waited:\n```diff\n{diff}```"
