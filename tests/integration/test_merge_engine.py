"""Merge engines, conflict analysis and landing against real git (and Weave when installed)."""

from pathlib import Path

import pytest

from gitforge.intent.weave import setup_repo
from gitforge.merge.conflicts import analyze_conflicts, render_conflicts
from gitforge.merge.engine import (
    GitMergeEngine,
    MergeResult,
    MergeSetupError,
    MergeStatus,
    WeaveMergeEngine,
)
from gitforge.merge.landing import LandingBlocked, TargetMoved, land
from gitforge.workspace.git import Git
from gitforge.workspace.worktrees import WorktreeManager
from tests.conftest import commit_all, edit_file, git, requires_weave

PRICING = "shop/pricing.py"
GROSS = "    gross = unit_price * quantity\n"


def agent_branch(repo: Path, agent: str, edits: list[tuple[str, str, str]]) -> str:
    """Create an agent branch from main with ``(file, old, new)`` edits; return its name."""
    worktree = WorktreeManager(repo, "t").create(agent, "main")
    for file, old, new in edits:
        edit_file(worktree.path / file, old, new)
    commit_all(worktree.path, f"{agent} work")
    return worktree.branch


@pytest.fixture
def engine(git_repo: Path) -> GitMergeEngine:
    return GitMergeEngine(git_repo, WorktreeManager(git_repo, "t").create_integration("main"))


def test_clean_merge_and_up_to_date(git_repo: Path, engine: GitMergeEngine) -> None:
    branch = agent_branch(
        git_repo, "a", [(PRICING, GROSS, "    gross = unit_price * quantity  # a\n")]
    )
    result = engine.merge("main", branch)
    assert result.status is MergeStatus.MERGED
    assert result.target_tip == Git(git_repo).rev_parse("main")
    assert "# a" in (engine.workdir / PRICING).read_text()
    assert git(git_repo, "rev-parse", "main") == result.target_tip  # main untouched

    land(git_repo, "main", result.target_tip, result.commit or "")
    assert engine.merge("main", branch).status is MergeStatus.UP_TO_DATE


def test_same_entity_conflict(git_repo: Path, engine: GitMergeEngine) -> None:
    first = agent_branch(
        git_repo, "a", [(PRICING, GROSS, "    gross = unit_price * quantity * 2\n")]
    )
    second = agent_branch(
        git_repo, "b", [(PRICING, GROSS, "    gross = unit_price * quantity * 3\n")]
    )
    merged = engine.merge("main", first)
    land(git_repo, "main", merged.target_tip, merged.commit or "")

    result = engine.merge("main", second)
    assert result.status is MergeStatus.CONFLICT
    assert result.conflicted_files == (PRICING,)
    assert engine.files_with_markers([PRICING]) == [PRICING]

    [file] = analyze_conflicts(Git(engine.workdir), [PRICING])
    [conflict] = file.entities
    assert conflict.entity_id == "shop/pricing.py::calculate_price"
    assert "* 2" in (conflict.ours or "") and "* 3" in (conflict.theirs or "")
    report = render_conflicts([file])
    assert "+    gross = unit_price * quantity * 2" in report
    assert "+    gross = unit_price * quantity * 3" in report

    (engine.workdir / PRICING).write_text(
        (git_repo / PRICING).read_text().replace("* 2", "* 2 * 3")
    )
    assert engine.files_with_markers([PRICING]) == []
    commit = engine.commit_resolution([PRICING])
    assert Git(engine.workdir).run("log", "-1", "--format=%P", commit).count(" ") == 1  # 2 parents


def test_weave_engine_requires_init(git_repo: Path) -> None:
    with pytest.raises(MergeSetupError, match="gitforge init"):
        WeaveMergeEngine(git_repo, git_repo)


@requires_weave
def test_weave_merges_appends_that_git_cannot(git_repo: Path) -> None:
    """Two agents add different functions at the end of one file: a line conflict for git,
    but separate entities for Weave."""
    end = "    return round_money(amount * TAX_RATES[region])\n"
    first = agent_branch(
        git_repo, "a", [(PRICING, end, end + "\n\ndef helper_a():\n    return 'a'\n")]
    )
    second = agent_branch(
        git_repo, "b", [(PRICING, end, end + "\n\ndef helper_b():\n    return 'b'\n")]
    )
    workdir = WorktreeManager(git_repo, "t").create_integration("main")

    plain = GitMergeEngine(git_repo, workdir)
    land(git_repo, "main", *_merged(plain.merge("main", first)))
    assert plain.merge("main", second).status is MergeStatus.CONFLICT
    plain.abort()

    setup_repo(git_repo)
    weave = WeaveMergeEngine(git_repo, workdir)
    result = weave.merge("main", second)
    assert result.status is MergeStatus.MERGED
    text = (workdir / PRICING).read_text()
    assert "def helper_a" in text and "def helper_b" in text


def _merged(result: MergeResult) -> tuple[str, str]:
    return result.target_tip, result.commit or ""


# --- landing ----------------------------------------------------------------------------


def test_landing_fast_forwards_clean_checkout(git_repo: Path, engine: GitMergeEngine) -> None:
    branch = agent_branch(
        git_repo, "a", [(PRICING, GROSS, "    gross = unit_price * quantity  # a\n")]
    )
    result = engine.merge("main", branch)
    land(git_repo, "main", result.target_tip, result.commit or "")
    assert git(git_repo, "rev-parse", "HEAD") == result.commit
    assert "# a" in (git_repo / PRICING).read_text()  # the user's checkout moved along


def test_landing_blocked_by_dirty_checkout(git_repo: Path, engine: GitMergeEngine) -> None:
    branch = agent_branch(
        git_repo, "a", [(PRICING, GROSS, "    gross = unit_price * quantity  # a\n")]
    )
    result = engine.merge("main", branch)
    edit_file(git_repo / "shop/cart.py", '"""Shopping cart."""', '"""Shopping cart!"""')
    with pytest.raises(LandingBlocked, match="uncommitted changes"):
        land(git_repo, "main", result.target_tip, result.commit or "")
    assert git(git_repo, "rev-parse", "main") == result.target_tip


def test_landing_without_checkout_and_target_moved(git_repo: Path, engine: GitMergeEngine) -> None:
    git(git_repo, "checkout", "-qb", "elsewhere")  # main no longer checked out anywhere
    branch = agent_branch(
        git_repo, "a", [(PRICING, GROSS, "    gross = unit_price * quantity  # a\n")]
    )
    result = engine.merge("main", branch)
    with pytest.raises(TargetMoved):
        land(git_repo, "main", "0" * 40, result.commit or "")
    land(git_repo, "main", result.target_tip, result.commit or "")
    assert git(git_repo, "rev-parse", "main") == result.commit
