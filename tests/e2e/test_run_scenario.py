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


def test_predicted_claim_scenario(git_repo: Path, tmp_path: Path) -> None:
    """Phase 3 done criterion: the predicted warning arrives before the conflicting write."""
    from gitforge.events.models import EntityChanged, NoticeDelivered, StalenessKind

    scenario = tmp_path / "scenario"
    shutil.copytree(SCENARIO.parent / "predicted-claim", scenario)
    run_file = scenario / "run.yaml"
    coordinator = "weave" if shutil.which("weave") else "memory"
    run_file.write_text(
        run_file.read_text()
        .replace("repo: ../../../../shop", f"repo: {git_repo}")
        .replace("port: 8787", f"port: {_free_port()}")
        .replace("coordinator: weave", f"coordinator: {coordinator}")
    )

    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()
    logs = {a: (forge.run_dir / f"{a}.log").read_text() for a in ("dev-1", "dev-2")}
    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, logs
    assert (summary.claims, summary.predicted, summary.errors) == (1, 1, 0)

    events = forge.collector.events
    warned = next(
        i for i, e in enumerate(events)
        if isinstance(e, NoticeDelivered) and e.kind is StalenessKind.PREDICTED
    )  # fmt: skip
    written = next(
        i for i, e in enumerate(events)
        if isinstance(e, EntityChanged) and e.agent_id == "dev-2"
        and e.entity_id == "shop/pricing.py::calculate_price"
    )  # fmt: skip
    assert warned < written, "the warning must reach dev-1 before dev-2's write"

    calls = list(read_calls(run_log_path(git_repo, "e2e", "dev-1")))
    assert [c.injected is not None for c in calls] == [False, True, True]
    assert "has been claimed by agent dev-2" in (calls[1].injected or "")
    assert "is being changed by agent dev-2" in (calls[2].injected or "")
    assert forge.claims.active_claims() == {}
