"""Thin wrapper over the git CLI (DEVELOPMENT.md §4: git via subprocess)."""

import io
import subprocess
import tarfile
from pathlib import Path


class GitError(RuntimeError):
    pass


class Git:
    """Runs git commands in one working directory (a repo or a worktree)."""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    def run(self, *args: str, check: bool = True) -> str:
        """Run ``git <args>`` and return stdout (trailing newline stripped)."""
        result = subprocess.run(
            ["git", *args], cwd=self.cwd, capture_output=True, text=True, check=False
        )
        if check and result.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result.stdout.rstrip("\n")

    def try_run(self, *args: str) -> tuple[int, str]:
        """Run ``git <args>`` without raising; return (exit code, stdout + stderr)."""
        result = subprocess.run(
            ["git", *args], cwd=self.cwd, capture_output=True, text=True, check=False
        )
        return result.returncode, result.stdout + result.stderr

    def rev_parse(self, ref: str) -> str:
        return self.run("rev-parse", "--verify", f"{ref}^{{commit}}")

    def show_file(self, commit: str, path: str) -> bytes | None:
        """Contents of ``path`` at ``commit``, or ``None`` if it does not exist there."""
        result = subprocess.run(
            ["git", "show", f"{commit}:{path}"], cwd=self.cwd, capture_output=True, check=False
        )
        return result.stdout if result.returncode == 0 else None

    def show_stage(self, stage: int, path: str) -> bytes | None:
        """A conflicted file's merge stage (1 base, 2 ours, 3 theirs), or ``None`` if absent."""
        result = subprocess.run(
            ["git", "show", f":{stage}:{path}"], cwd=self.cwd, capture_output=True, check=False
        )
        return result.stdout if result.returncode == 0 else None

    def is_ancestor(self, commit: str, of: str) -> bool:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, of], cwd=self.cwd, check=False
        )
        return result.returncode == 0

    def changed_files(self, old: str, new: str) -> list[str]:
        """Paths that differ between two commits."""
        output = self.run("diff", "--name-only", "--no-renames", old, new)
        return [line for line in output.splitlines() if line]

    def dirty_files(self, base: str) -> list[str]:
        """Paths in the working tree that differ from ``base``, including untracked files."""
        changed = self.run("diff", "--name-only", "--no-renames", base).splitlines()
        untracked = self.run("ls-files", "--others", "--exclude-standard").splitlines()
        return sorted({p for p in [*changed, *untracked] if p})

    def git_dir(self) -> Path:
        """The repository's common git directory (shared by all worktrees)."""
        return (self.cwd / self.run("rev-parse", "--git-common-dir")).resolve()


def init_repo(path: Path, message: str, identity: tuple[str, str], branch: str = "main") -> str:
    """Make ``path`` a new git repo with everything in it committed; return the commit."""
    name, email = identity
    git = Git(path)
    git.run("init", "-q", "-b", branch)
    git.run("add", ".")
    git.run("-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", message)
    return git.rev_parse("HEAD")


def export_tree(repo: Path, ref: str, dest: Path) -> None:
    """Write the files of ``ref`` (no history) to the new directory ``dest``."""
    result = subprocess.run(
        ["git", "archive", "--format=tar", ref], cwd=repo, capture_output=True, check=False
    )
    if result.returncode != 0:
        raise GitError(f"git archive {ref} failed: {result.stderr.decode().strip()}")
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as tar:
        tar.extractall(dest, filter="data")
