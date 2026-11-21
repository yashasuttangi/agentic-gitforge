"""Screenshots are committed to the orphan evidence branch, not to any code branch."""

from pathlib import Path

from gitforge.issues.pr import EVIDENCE_BRANCH, publish_screenshots
from tests.conftest import git


def test_publish_screenshots(git_repo: Path, tmp_path: Path) -> None:
    head = git(git_repo, "rev-parse", "HEAD")
    status = git(git_repo, "status", "--porcelain")
    shots = tmp_path / "shots"
    shots.mkdir()
    for name in ("index-before.png", "index-after.png"):
        (shots / name).write_bytes(name.encode())

    first = publish_screenshots(git_repo, "gh-1", sorted(shots.iterdir()))
    second = publish_screenshots(git_repo, "local-2", [shots / "index-after.png"])
    assert git(git_repo, "rev-parse", EVIDENCE_BRANCH) == second
    assert git(git_repo, "rev-parse", f"{second}^") == first  # history accumulates
    assert git(git_repo, "rev-list", "--max-parents=0", first) == first  # orphan: no code history
    files = git(git_repo, "ls-tree", "-r", "--name-only", second).splitlines()
    assert files == ["gh-1/index-after.png", "gh-1/index-before.png", "local-2/index-after.png"]
    assert git(git_repo, "show", f"{second}:gh-1/index-before.png") == "index-before.png"
    assert git(git_repo, "log", "-1", "--format=%an", second) == "GitForge"
    # The checkout, its index and the current branch are untouched.
    assert git(git_repo, "rev-parse", "HEAD") == head
    assert git(git_repo, "status", "--porcelain") == status
