"""Worktrees, change tracking and watching against real git repos."""

import time
from collections.abc import Callable
from pathlib import Path

from gitforge.workspace.git import Git
from gitforge.workspace.tracker import ChangeTracker
from gitforge.workspace.watcher import BranchMonitor, WorktreeWatcher
from gitforge.workspace.worktrees import EXCLUDE_ENTRY, WorktreeManager, remove_all_worktrees
from tests.conftest import edit_file, git

PRICING = "shop/pricing.py"


def wait_until(condition: Callable[[], bool], timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def test_create_and_remove_worktrees(git_repo: Path) -> None:
    manager = WorktreeManager(git_repo, "run1")
    worktree = manager.create("dev-1", "main")

    assert worktree.path == git_repo / ".gitforge/worktrees/run1/dev-1"
    assert (worktree.path / PRICING).exists()
    assert worktree.branch == "gitforge/run1/dev-1"
    assert worktree.base_commit == Git(git_repo).rev_parse("main")
    assert EXCLUDE_ENTRY in (git_repo / ".git/info/exclude").read_text().splitlines()
    assert git(git_repo, "status", "--porcelain") == ""  # repo itself stays clean

    manager.create("dev-2", "main")
    assert len(remove_all_worktrees(git_repo)) == 2
    assert "gitforge/run1/dev-1" in git(git_repo, "branch", "--list", "gitforge/*")


def test_tracker_reports_change_revert_add_delete(git_repo: Path) -> None:
    worktree = WorktreeManager(git_repo, "r").create("a", "main")
    tracker = ChangeTracker()
    tracker.add_agent("a", worktree.path, worktree.base_commit)
    pricing = worktree.path / PRICING
    original = pricing.read_text()

    edit_file(pricing, "gross = unit_price * quantity", "gross = unit_price * quantity * 1.0")
    [change] = tracker.update_file("a", PRICING)
    assert change.entity_id == "shop/pricing.py::calculate_price"
    assert change.base_version != change.new_version
    assert tracker.update_file("a", PRICING) == []  # no news
    assert set(tracker.changes_of("a")) == {change.entity_id}

    pricing.write_text(original)
    [reverted] = tracker.update_file("a", PRICING)
    assert reverted.reverted and tracker.changes_of("a") == {}

    pricing.write_text(original + "\n\ndef new_helper(x):\n    return x + 1\n")
    [added] = tracker.update_file("a", PRICING)
    assert (added.entity_id, added.base_version) == ("shop/pricing.py::new_helper", None)

    (worktree.path / "shop/discounts.py").unlink()
    deleted = tracker.scan("a")
    assert {c.entity_id for c in deleted if c.new_version is None} == {
        "shop/discounts.py::Coupon",
        "shop/discounts.py::validate_coupon",
        "shop/discounts.py::best_coupon",
    }


def test_watcher_reports_python_file_changes(git_repo: Path) -> None:
    seen: list[str] = []
    watcher = WorktreeWatcher(git_repo, seen.append, debounce_s=0.05)
    watcher.start()
    try:
        edit_file(git_repo / PRICING, "gross =", "gross  =")
        (git_repo / "notes.txt").write_text("ignored")
        assert wait_until(lambda: PRICING in seen)
    finally:
        watcher.stop()
    assert "notes.txt" not in seen


def test_branch_monitor_detects_new_commits(git_repo: Path) -> None:
    moves: list[tuple[str, str]] = []
    monitor = BranchMonitor(git_repo, "main", lambda old, new: moves.append((old, new)))
    before = monitor.head
    monitor.poll()
    assert moves == []

    edit_file(git_repo / PRICING, "gross =", "gross  =")
    git(git_repo, "commit", "-qam", "tweak")
    monitor.poll()
    assert moves == [(before, Git(git_repo).rev_parse("main"))]
