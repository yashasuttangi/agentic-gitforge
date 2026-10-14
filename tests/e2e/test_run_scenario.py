"""Phase 2 done criterion, end to end: real proxy server, watcher and agent subprocesses."""

import shutil
import socket
from pathlib import Path

from gitforge.config import load_run_config
from gitforge.forge import Forge, run_log_path
from gitforge.proxy.calllog import read_calls
from gitforge.staleness.notices import OPEN_TAG

SCENARIO = Path(__file__).parents[2] / "eval/scenarios/two-agent-collision"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_two_agent_collision_scenario(git_repo: Path, tmp_path: Path) -> None:
    scenario = tmp_path / "scenario"
    shutil.copytree(SCENARIO, scenario)
    run_file = scenario / "run.yaml"
    run_file.write_text(
        run_file.read_text()
        .replace("repo: ../../../../shop", f"repo: {git_repo}")
        .replace("port: 8787", f"port: {_free_port()}")
    )

    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()

    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, (
        forge.run_dir / "dev-1.log"
    ).read_text() + (forge.run_dir / "dev-2.log").read_text()
    assert summary.notices_delivered == 1
    assert summary.errors == 0

    first, second = read_calls(run_log_path(git_repo, "e2e", "dev-1"))
    assert first.injected is None
    assert second.injected is not None and second.injected.startswith(OPEN_TAG)
    assert "shop/pricing.py::calculate_price" in second.injected
