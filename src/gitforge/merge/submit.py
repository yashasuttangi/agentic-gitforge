"""Agent submissions: commit the agent's worktree, queue it, and report the outcome.

After a conflict rejection, the target branch is merged into the agent's worktree, so the
agent sees the conflict markers in its own files, resolves them, and submits again.
"""

import threading
from collections.abc import Mapping
from concurrent.futures import Future

from gitforge.merge.queue import MergeOutcome, MergeQueue, OutcomeStatus, RejectReason, Submission
from gitforge.workspace.git import Git
from gitforge.workspace.worktrees import Worktree

# Never commit interpreter and tool caches, even when the target repo does not ignore them.
CACHE_EXCLUDES = (
    ":(exclude,glob)**/__pycache__/**",
    ":(exclude,glob)**/*.pyc",
    ":(exclude,glob)**/.pytest_cache/**",
    ":(exclude,glob)**/.mypy_cache/**",
    ":(exclude,glob)**/.ruff_cache/**",
)


def agent_identity(agent_id: str) -> tuple[str, str]:
    return agent_id, f"{agent_id}@gitforge.invalid"


class SubmissionService:
    def __init__(
        self, queue: MergeQueue, worktrees: Mapping[str, Worktree], target_branch: str
    ) -> None:
        self.queue = queue
        self.target_branch = target_branch
        self.worktrees: dict[str, Worktree] = {}
        self._locks: dict[str, threading.Lock] = {}
        for agent_id, worktree in worktrees.items():
            self.add_agent(agent_id, worktree)

    def add_agent(self, agent_id: str, worktree: Worktree) -> None:
        self.worktrees[agent_id] = worktree
        self._locks[agent_id] = threading.Lock()

    def submit(self, agent_id: str, message: str) -> MergeOutcome:
        """Commit, queue and wait for the outcome (used by the ``submit_work`` tool)."""
        with self._locks[agent_id]:
            prepared = self._prepare(agent_id, message)
            if isinstance(prepared, MergeOutcome):
                return prepared
            outcome = self.queue.submit(prepared).result()
            if outcome.status is OutcomeStatus.REJECTED and outcome.reason == RejectReason.CONFLICT:
                self._merge_target_into(agent_id)
            return outcome

    def submit_async(self, agent_id: str, message: str) -> Future[MergeOutcome] | None:
        """Commit and queue without waiting (used when an agent exits with unsubmitted work)."""
        with self._locks[agent_id]:
            prepared = self._prepare(agent_id, message)
            return None if isinstance(prepared, MergeOutcome) else self.queue.submit(prepared)

    def describe(self, agent_id: str, outcome: MergeOutcome) -> str:
        text = outcome.describe(self.target_branch)
        if outcome.status is OutcomeStatus.REJECTED and outcome.reason == RejectReason.CONFLICT:
            text += (
                f"\n\n{self.target_branch} has been merged into your workspace. Resolve the "
                "conflict markers in the files above, keeping both intents where possible, "
                "then call submit_work again."
            )
        return text

    def has_unsubmitted_work(self, agent_id: str) -> bool:
        worktree = self.worktrees[agent_id]
        git = Git(worktree.path)
        if git.run("status", "--porcelain", "--", ".", *CACHE_EXCLUDES):
            return True
        head = git.rev_parse("HEAD")
        return head != worktree.base_commit and not git.is_ancestor(head, self.target_branch)

    def _prepare(self, agent_id: str, message: str) -> Submission | MergeOutcome:
        worktree = self.worktrees[agent_id]
        git = Git(worktree.path)
        git.run("add", "--all", "--", ".", *CACHE_EXCLUDES)
        if git.try_run("diff", "--cached", "--quiet")[0] != 0:
            name, email = agent_identity(agent_id)
            git.run("-c", f"user.name={name}", "-c", f"user.email={email}",
                    "commit", "--quiet", "-m", message or f"Work by {agent_id}")  # fmt: skip
        head = git.rev_parse("HEAD")
        if head == worktree.base_commit or git.is_ancestor(head, self.target_branch):
            return MergeOutcome(OutcomeStatus.NOTHING, "no changes since your last accepted work")
        return Submission(agent_id, worktree.branch, head, message)

    def _merge_target_into(self, agent_id: str) -> None:
        name, email = agent_identity(agent_id)
        Git(self.worktrees[agent_id].path).try_run(
            "-c", f"user.name={name}", "-c", f"user.email={email}",
            "merge", "--no-edit", self.target_branch,
        )  # fmt: skip
