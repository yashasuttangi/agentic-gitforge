"""Resolver agent for same-entity conflicts (DEVELOPMENT.md §8, phase 4).

The resolver works in the integration worktree while the merge is in progress. It gets both
intents (the tasks behind each side) and both entity diffs, edits the conflicted files to
remove every conflict marker, and exits. The queue then checks for leftover markers, commits
the resolution and runs the tests as for any other merge.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from gitforge.config import AgentConfig
from gitforge.merge.conflicts import FileConflict, render_conflicts


@dataclass(frozen=True)
class Intent:
    agent_id: str | None  # None: changes already on the target branch, origin unknown
    task: str


@dataclass(frozen=True)
class ResolutionRequest:
    workdir: Path
    files: list[str]
    conflicts: list[FileConflict]
    incoming: Intent  # the submitting agent ("theirs")
    existing: list[Intent]  # whoever landed the target-side changes ("ours")


class Resolver(Protocol):
    def resolve(self, request: ResolutionRequest) -> bool:
        """Try to resolve the conflicts in ``request.workdir``. True if the resolver finished."""
        ...


def resolution_prompt(request: ResolutionRequest) -> str:
    existing = (
        "\n".join(f"- {i.agent_id or 'target branch'}: {i.task}" for i in request.existing)
        or "- (unknown: changes already on the target branch)"
    )
    files = ", ".join(request.files)
    return (
        "You are resolving a merge conflict between two changes to this repository.\n\n"
        f"Changes already on the target branch were made for:\n{existing}\n\n"
        f"The incoming change by {request.incoming.agent_id} was made for:\n"
        f"- {request.incoming.task}\n\n"
        f"Conflicted files: {files}\n\n"
        "Both sides changed these entities:\n"
        f"{render_conflicts(request.conflicts, 'target branch', 'incoming')}\n\n"
        "Edit the conflicted files so that both intents are preserved where possible, and "
        "remove every conflict marker (<<<<<<<, =======, >>>>>>>). Do not commit; GitForge "
        "commits the resolution and runs the tests."
    )


Launcher = Callable[[AgentConfig, Path], int]  # (agent config, workdir) -> exit code


class AgentResolver:
    """Runs a configured agent (preset, command or script) as the resolver."""

    def __init__(self, config: AgentConfig, launch: Launcher) -> None:
        self.config = config
        self.launch = launch

    def resolve(self, request: ResolutionRequest) -> bool:
        agent = replace(self.config, task=resolution_prompt(request))
        return self.launch(agent, request.workdir) == 0
