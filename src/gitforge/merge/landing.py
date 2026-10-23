"""Move the target branch to a verified merge commit, without surprising the user.

- If the target branch is checked out somewhere (usually the user's main checkout), that
  checkout is fast-forwarded, but only when it has no uncommitted changes to tracked files.
- Otherwise the branch ref is updated with compare-and-swap.
Either way, if the branch moved since the merge started, nothing is changed.
"""

from pathlib import Path

from gitforge.workspace.git import Git


class LandingError(RuntimeError):
    pass


class TargetMoved(LandingError):
    """The target branch changed while the merge was being verified."""


class LandingBlocked(LandingError):
    """Landing would disturb the user's checkout."""


def land(repo: Path, branch: str, expected_tip: str, new_commit: str) -> None:
    git = Git(repo)
    if git.rev_parse(branch) != expected_tip:
        raise TargetMoved(f"{branch} moved since the merge started")
    checkout = checkout_of(git, branch)
    if checkout is None:
        code, output = git.try_run("update-ref", f"refs/heads/{branch}", new_commit, expected_tip)
        if code != 0:
            raise TargetMoved(output.strip())
        return
    work = Git(checkout)
    if work.run("status", "--porcelain", "--untracked-files=no"):
        raise LandingBlocked(
            f"{checkout} has uncommitted changes on {branch}; commit or stash them to land merges"
        )
    code, output = work.try_run("merge", "--ff-only", "--quiet", new_commit)
    if code != 0:
        raise LandingBlocked(f"could not fast-forward {checkout}: {output.strip()}")


def checkout_of(git: Git, branch: str) -> Path | None:
    """The worktree that has ``branch`` checked out, if any."""
    path: Path | None = None
    for line in git.run("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line == f"branch refs/heads/{branch}":
            return path
    return None
