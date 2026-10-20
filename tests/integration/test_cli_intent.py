from pathlib import Path

from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.events.bus import EventBus
from gitforge.events.models import ClaimAcquired, RunStarted
from gitforge.store.db import Database, default_db_path
from gitforge.store.recorder import Recorder
from tests.conftest import git, requires_weave

runner = CliRunner()


@requires_weave
def test_init_configures_weave_locally(git_repo: Path) -> None:
    result = runner.invoke(app, ["init", "--repo", str(git_repo)])
    assert result.exit_code == 0, result.output
    assert "*.py merge=weave" in (git_repo / ".git/info/attributes").read_text()
    assert git(git_repo, "config", "merge.weave.name") == "Entity-level semantic merge"
    assert "/.gitforge/" in (git_repo / ".git/info/exclude").read_text()
    assert git(git_repo, "status", "--porcelain") == ""  # tracked files untouched


def test_init_requires_a_git_repo(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert result.exit_code == 1
    assert "init failed" in result.output


def test_claims_command(git_repo: Path) -> None:
    assert "No GitForge runs" in runner.invoke(app, ["claims", "--repo", str(git_repo)]).output
    db = Database(default_db_path(git_repo))
    bus = EventBus()
    Recorder(db, "r1").attach(bus)
    bus.publish(RunStarted(run_id="r1", repo=str(git_repo), target_branch="main", base_commit="c"))
    bus.publish(ClaimAcquired(agent_id="dev-2", entity_id="shop/pricing.py::calculate_price"))
    result = runner.invoke(app, ["claims", "--repo", str(git_repo)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "shop/pricing.py::calculate_price" in result.output and "dev-2" in result.output
