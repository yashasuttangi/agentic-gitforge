"""One git worktree (and branch) per agent per run.

Layout (docs/decisions/0006-runs-and-worktrees.md):
    branch:   gitforge/<run_id>/<agent_id>
    worktree: <repo>/.gitforge/worktrees/<run_id>/<agent_id>

``.gitforge/`` is added to ``.git/info/exclude`` so the target repo's files are untouched.
"""

from dataclasses import dataclass
from pathlib import Path

from gitforge.config import STATE_DIR
from gitforge.workspace.git import Git

EXCLUDE_ENTRY = f"/{STATE_DIR.as_posix()}/"
INTEGRATION_DIR = "_integration"  # agent ids start alphanumeric, so this never clashes


@dataclass(frozen=True)
class Worktree:
    agent_id: str
    path: Path
    branch: str
    base_commit: str


class WorktreeManager:
    def __init__(self, repo: Path, run_id: str) -> None:
        self.repo = repo.resolve()
        self.run_id = run_id
        self.git = Git(self.repo)
        self.root = self.repo / STATE_DIR / "worktrees" / run_id

    def create(self, agent_id: str, base_ref: str) -> Worktree:
        """Create a worktree for ``agent_id`` on a new branch starting at ``base_ref``."""
        exclude_state_dir(self.repo)
        base_commit = self.git.rev_parse(base_ref)
        branch = f"gitforge/{self.run_id}/{agent_id}"
        path = self.root / agent_id
        self.git.run("worktree", "add", "-b", branch, str(path), base_commit)
        return Worktree(agent_id=agent_id, path=path, branch=branch, base_commit=base_commit)

    def create_integration(self, base_ref: str) -> Path:
        """A detached worktree where the merge queue merges and tests (never checked out
        on a branch, so it never blocks the user's checkout)."""
        exclude_state_dir(self.repo)
        path = self.root / INTEGRATION_DIR
        self.git.run("worktree", "add", "--detach", str(path), self.git.rev_parse(base_ref))
        return path

    def remove(self, worktree: Worktree) -> None:
        """Remove the worktree directory. The branch (the agent's work) is kept."""
        self.git.run("worktree", "remove", "--force", str(worktree.path))


def exclude_state_dir(repo: Path) -> None:
    """Add ``/.gitforge/`` to the repo's ``.git/info/exclude`` (local, untracked)."""
    exclude = Git(repo).git_dir() / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    if EXCLUDE_ENTRY not in text.splitlines():
        separator = "" if not text or text.endswith("\n") else "\n"
        with exclude.open("a") as f:
            f.write(f"{separator}{EXCLUDE_ENTRY}\n")


def remove_all_worktrees(repo: Path) -> list[Path]:
    """Remove every GitForge worktree in ``repo`` (branches are kept). Returns removed paths."""
    git = Git(repo.resolve())
    root = (repo / STATE_DIR / "worktrees").resolve()
    removed = []
    for line in git.run("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
            if path.is_relative_to(root):
                git.run("worktree", "remove", "--force", str(path))
                removed.append(path)
    git.run("worktree", "prune")
    return removed
