"""Bringing landed work into an agent's worktree (real git, sample repo)."""

from pathlib import Path

from gitforge.merge.sync import (
    SyncStatus,
    describe_update,
    entity_in_worktree,
    has_unlanded_change,
    update_from_target,
)
from gitforge.workspace.git import Git
from gitforge.workspace.worktrees import WorktreeManager
from tests.conftest import commit_all, edit_file

PRICE = "shop/pricing.py::calculate_price"
TAX = "shop/pricing.py::calculate_tax"
GROSS = "    gross = unit_price * quantity\n"


def test_update_brings_landed_work_and_keeps_local_edits(git_repo: Path) -> None:
    base = Git(git_repo).rev_parse("main")
    worktree = WorktreeManager(git_repo, "run").create("dev-1", "main").path
    edit_file(git_repo / "shop/pricing.py", GROSS, "    gross = unit_price * quantity * 2\n")
    commit_all(git_repo, "double prices")  # lands on main
    edit_file(worktree / "shop/pricing.py", "    return round_money(amount * TAX_RATES[region])",
              "    return round_money(amount * TAX_RATES[region] * 1.0)")  # fmt: skip

    assert not has_unlanded_change(worktree, base, "main", PRICE)  # dev-1 never touched it
    assert has_unlanded_change(worktree, base, "main", TAX)
    sync = update_from_target(worktree, "dev-1", "main")
    assert sync.status is SyncStatus.MERGED
    assert "* 2" in (entity_in_worktree(worktree, PRICE) or "")
    assert "* 1.0" in (entity_in_worktree(worktree, TAX) or "")  # saved, then merged
    assert not has_unlanded_change(worktree, base, "main", PRICE)

    text = describe_update(sync, worktree, PRICE, "main")
    assert "changed while you waited" in text and "+    gross = unit_price * quantity * 2" in text
    assert describe_update(sync, worktree, "shop/cart.py::Cart.total", "main").endswith(
        "`shop/cart.py::Cart.total` itself did not change."
    )
    again = update_from_target(worktree, "dev-1", "main")
    assert again.status is SyncStatus.UP_TO_DATE


def test_update_leaves_conflicts_for_the_agent(git_repo: Path) -> None:
    worktree = WorktreeManager(git_repo, "run").create("dev-1", "main").path
    edit_file(git_repo / "shop/pricing.py", GROSS, "    gross = unit_price * quantity * 2\n")
    commit_all(git_repo, "double prices")
    edit_file(worktree / "shop/pricing.py", GROSS, "    gross = unit_price * quantity * 3\n")

    sync = update_from_target(worktree, "dev-1", "main")
    assert (sync.status, sync.files) == (SyncStatus.CONFLICT, ["shop/pricing.py"])
    assert "<<<<<<<" in (worktree / "shop/pricing.py").read_text()
    assert "conflict markers in shop/pricing.py" in describe_update(sync, worktree, PRICE, "main")
