"""Merge engines (DEVELOPMENT.md §7, ``MergeEngine``).

Merges happen in a dedicated integration worktree on a detached HEAD, never in the user's
checkout. ``GitMergeEngine`` uses whatever merge drivers git is configured with;
``WeaveMergeEngine`` additionally requires Weave to be the driver for Python files, so
changes to different entities of one file merge cleanly.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from gitforge.intent.weave import is_repo_configured
from gitforge.workspace.git import Git

MERGE_IDENTITY = ("GitForge merge queue", "merge-queue@gitforge.invalid")
_MARKER = re.compile(r"^(<{7}|>{7})( |$)|^={7}$", re.MULTILINE)


class MergeStatus(StrEnum):
    MERGED = "merged"
    UP_TO_DATE = "up_to_date"  # the agent branch adds nothing new
    CONFLICT = "conflict"
    ERROR = "error"


@dataclass(frozen=True)
class MergeResult:
    status: MergeStatus
    target_tip: str  # target commit the merge started from (for compare-and-swap landing)
    commit: str | None = None  # merge commit, when merged
    conflicted_files: tuple[str, ...] = ()
    output: str = ""


class MergeEngine(Protocol):
    def merge(self, target_branch: str, agent_branch: str) -> MergeResult: ...

    def commit_resolution(self, files: list[str]) -> str:
        """Stage resolved ``files`` and conclude the in-progress merge; return the commit."""
        ...

    def abort(self) -> None: ...

    def files_with_markers(self, files: list[str]) -> list[str]:
        """Files that still contain conflict markers."""
        ...

    @property
    def workdir(self) -> Path: ...


class MergeSetupError(RuntimeError):
    pass


class GitMergeEngine:
    def __init__(self, repo: Path, workdir: Path) -> None:
        self.repo = repo
        self._workdir = workdir
        self.git = Git(workdir)

    @property
    def workdir(self) -> Path:
        return self._workdir

    def merge(self, target_branch: str, agent_branch: str) -> MergeResult:
        tip = Git(self.repo).rev_parse(target_branch)
        self._reset(tip)
        code, output = self._git(
            "merge", "--no-ff", "--no-edit", "-m", f"Merge {agent_branch} into {target_branch}",
            agent_branch,
        )  # fmt: skip
        if code == 0:
            head = self.git.rev_parse("HEAD")
            status = MergeStatus.UP_TO_DATE if head == tip else MergeStatus.MERGED
            return MergeResult(status, tip, head, output=output)
        conflicted = tuple(self.git.run("diff", "--name-only", "--diff-filter=U").splitlines())
        status = MergeStatus.CONFLICT if conflicted else MergeStatus.ERROR
        return MergeResult(status, tip, conflicted_files=conflicted, output=output)

    def commit_resolution(self, files: list[str]) -> str:
        self.git.run("add", "--", *files)
        code, output = self._git("commit", "--no-edit")
        if code != 0:
            raise MergeSetupError(f"could not commit the resolution: {output.strip()}")
        return self.git.rev_parse("HEAD")

    def abort(self) -> None:
        self.git.try_run("merge", "--abort")
        self.git.try_run("reset", "--hard")

    def files_with_markers(self, files: list[str]) -> list[str]:
        """Files that still contain conflict markers."""
        return [f for f in files if _MARKER.search(_read(self._workdir / f))]

    def _reset(self, tip: str) -> None:
        self.abort()
        self.git.run("checkout", "--quiet", "--detach", tip)
        self.git.run("clean", "-fdq")

    def _git(self, *args: str) -> tuple[int, str]:
        name, email = MERGE_IDENTITY
        return self.git.try_run("-c", f"user.name={name}", "-c", f"user.email={email}", *args)


class WeaveMergeEngine(GitMergeEngine):
    def __init__(self, repo: Path, workdir: Path) -> None:
        if not is_repo_configured(repo):
            raise MergeSetupError(
                f"Weave is not the merge driver in {repo}. Run: gitforge init --repo {repo}"
            )
        super().__init__(repo, workdir)


def _read(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""
