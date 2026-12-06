"""Phase 2 done criterion, end to end: real proxy server, watcher and agent subprocesses."""

import shutil
import socket
from pathlib import Path

import yaml

from gitforge.config import load_run_config
from gitforge.forge import Forge, run_log_path
from gitforge.intent.weave import setup_repo
from gitforge.proxy.calllog import read_calls
from gitforge.staleness.notices import OPEN_TAG

SCENARIO = Path(__file__).parents[2] / "eval/scenarios/two-agent-collision"


def prepare_scenario(name: str, repo: Path, tmp_path: Path) -> Path:
    """Copy a scenario, point it at ``repo`` on a free port, and adapt it to this machine:
    with Weave installed, run `gitforge init`'s setup; without it, use the fallbacks."""
    scenario = tmp_path / name
    shutil.copytree(SCENARIO.parent / name, scenario)
    run_file = scenario / "run.yaml"
    data = yaml.safe_load(run_file.read_text())
    data["repo"] = str(repo)
    data.setdefault("proxy", {})["port"] = _free_port()
    if shutil.which("weave"):
        setup_repo(repo)
    else:  # both default to Weave, whether or not the run file names them
        data["coordinator"] = "memory"
        data.setdefault("merge", {})["engine"] = "git"
    run_file.write_text(yaml.safe_dump(data, sort_keys=False))
    return run_file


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
    assert summary.incomplete == {  # neither calls submit_work
        "dev-1": "it ended without submitting any work",
        "dev-2": "it ended without submitting, and the work it left was not landed",
    }
    from gitforge.store.db import Database, default_db_path

    db = Database(default_db_path(git_repo))
    rows = db.query("SELECT DISTINCT status FROM agents WHERE run_id = 'e2e'")
    assert [tuple(r) for r in rows] == [("incomplete",)]
    db.close()

    first, second = read_calls(run_log_path(git_repo, "e2e", "dev-1"))
    assert first.injected is None
    assert second.injected is not None and second.injected.startswith(OPEN_TAG)
    assert "shop/pricing.py::calculate_price" in second.injected


def test_predicted_claim_scenario(git_repo: Path, tmp_path: Path) -> None:
    """Phase 3 done criterion: the predicted warning arrives before the conflicting write."""
    from gitforge.events.models import EntityChanged, NoticeDelivered, StalenessKind

    run_file = prepare_scenario("predicted-claim", git_repo, tmp_path)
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


def test_broken_merge_scenario(git_repo: Path, tmp_path: Path) -> None:
    """Phase 4 done criterion: a broken merge is rejected and the responsible agent receives
    the failure; the fixed resubmission lands and other agents are notified."""
    from gitforge.events.models import MergeRejected

    run_file = prepare_scenario("broken-merge", git_repo, tmp_path)
    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()
    logs = {a: (forge.run_dir / f"{a}.log").read_text() for a in ("dev-1", "dev-2")}
    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, logs
    assert (summary.merges_rejected, summary.merges_accepted, summary.errors) == (1, 1, 0)

    # dev-1 received the failing test output in its submit_work result.
    assert "REJECTED: tests failed" in logs["dev-1"]
    assert "test_calculate_price_with_discount" in logs["dev-1"]
    [rejection] = forge.collector.of(MergeRejected)
    assert rejection.agent_id == "dev-1" and rejection.reason == "tests failed"

    # Only the fix landed, and the user's checkout of main moved with it.
    pricing = (git_repo / "shop/pricing.py").read_text()
    assert "# fee is applied at checkout" in pricing and "off by one" not in pricing

    # dev-2 had calculate_price in context and learned it changed on main.
    calls = list(read_calls(run_log_path(git_repo, "e2e", "dev-2")))
    assert "`shop/pricing.py::calculate_price` was changed on the target branch" in (
        calls[1].injected or ""
    )


def test_conflict_resolver_scenario(git_repo: Path, tmp_path: Path) -> None:
    from gitforge.events.models import MergeConflictDetected, ResolverFinished

    run_file = prepare_scenario("conflict-resolver", git_repo, tmp_path)
    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()
    logs = {a: (forge.run_dir / f"{a}.log").read_text() for a in ("dev-1", "dev-2")}
    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, logs
    assert (summary.merges_accepted, summary.merges_rejected, summary.errors) == (2, 0, 0)

    [conflict] = forge.collector.of(MergeConflictDetected)
    assert (conflict.agent_id, conflict.entities) == ("dev-2", ["shop/pricing.py::calculate_price"])
    assert [e.resolved for e in forge.collector.of(ResolverFinished)] == [True]
    assert "reordered (dev-2)" in (git_repo / "shop/pricing.py").read_text()
    assert (forge.run_dir / "resolver.log").exists()


def test_claim_wait_scenario(git_repo: Path, tmp_path: Path) -> None:
    """ADR 0015, layer 1: a rejected claim is waited for, not abandoned. The claim passes to
    the waiter only once the holder's change has landed, and the waiter builds on it."""
    from gitforge.events.models import (
        ClaimReleaseDeferred,
        ClaimWaitEnded,
        MergeAccepted,
        WaitOutcome,
    )

    run_file = prepare_scenario("claim-wait", git_repo, tmp_path)
    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()
    logs = {a: (forge.run_dir / f"{a}.log").read_text() for a in ("dev-1", "dev-2")}
    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, logs
    assert (summary.merges_accepted, summary.merges_rejected, summary.errors) == (2, 0, 0)
    assert summary.incomplete == {}

    [deferred] = forge.collector.of(ClaimReleaseDeferred)
    assert (deferred.agent_id, deferred.waiting) == ("dev-2", ["dev-1"])
    events = forge.collector.events
    landed = next(
        i for i, e in enumerate(events) if isinstance(e, MergeAccepted) and e.agent_id == "dev-2"
    )
    granted = next(
        i for i, e in enumerate(events)
        if isinstance(e, ClaimWaitEnded) and e.outcome is WaitOutcome.GRANTED
    )  # fmt: skip
    assert landed < granted, "the claim passes to dev-1 only after dev-2's change landed"

    assert "GRANTED: you now hold the claim on shop/pricing.py::calculate_price" in logs["dev-1"]
    assert "changed while you waited" in logs["dev-1"]
    pricing = (git_repo / "shop/pricing.py").read_text()
    assert "unit_price must be non-negative" in pricing and "# bulk discount" in pricing
    assert forge.claims.active_claims() == {}


def test_deadlock_coordinator_scenario(git_repo: Path, tmp_path: Path) -> None:
    """ADR 0015, layer 2: a wait that would deadlock goes to the coordinator, whose decision
    unblocks both agents; both changes land."""
    from gitforge.events.models import (
        CoordinationDecided,
        CoordinatorMessageDelivered,
        DeadlockDetected,
    )

    run_file = prepare_scenario("deadlock-coordinator", git_repo, tmp_path)
    forge = Forge(load_run_config(run_file), run_id="e2e")
    summary = forge.run()
    logs = {a: (forge.run_dir / f"{a}.log").read_text() for a in ("dev-1", "dev-2", "coordinator")}
    assert summary.agent_returncodes == {"dev-1": 0, "dev-2": 0}, logs
    assert (summary.merges_accepted, summary.merges_rejected, summary.errors) == (2, 0, 0), logs
    assert summary.incomplete == {}

    [deadlock] = forge.collector.of(DeadlockDetected)
    assert (deadlock.agent_id, deadlock.cycle) == ("dev-2", ["dev-2", "dev-1"])
    [decided] = forge.collector.of(CoordinationDecided)
    assert decided.decided_by == "coordinator"
    assert decided.releases == ["dev-2:shop/pricing.py::calculate_tax"]
    assert "Decision recorded for case-1" in logs["coordinator"]
    prompt = (forge.run_dir / "case-1.md").read_text()
    assert "dev-2 cannot wait for `shop/pricing.py::calculate_price`" in prompt

    assert "COORDINATOR (case-1): dev-1 goes first" in logs["dev-2"]
    assert "Instruction: Leave calculate_tax to dev-1." in logs["dev-2"]
    [delivered] = forge.collector.of(CoordinatorMessageDelivered)
    assert (delivered.agent_id, delivered.case_id) == ("dev-1", "case-1")
    calls = list(read_calls(run_log_path(git_repo, "e2e", "dev-1")))
    assert "You now hold calculate_tax too." in (calls[-1].injected or "")

    pricing = (git_repo / "shop/pricing.py").read_text()
    for change in ("exempt: bool = False", "# bulk discount", "unit_price must be non-negative"):
        assert change in pricing
    assert forge.claims.active_claims() == {}
