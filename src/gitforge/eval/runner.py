"""Run one scenario under one configuration, in a fresh copy of its repo."""

import asyncio
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from gitforge.eval.configs import Configuration
from gitforge.eval.metrics import DEFAULT_PRICE_MODEL, FinalCheck, RunMetrics, compute_metrics
from gitforge.eval.repos import prepare_repo
from gitforge.eval.scenarios import TARGET_BRANCH, Scenario
from gitforge.forge import Forge
from gitforge.intent.weave import setup_repo, weave_version
from gitforge.workspace.git import export_tree

RUN_TIMEOUT_S = 300.0
OUTPUT_TAIL = 2000


@dataclass(frozen=True)
class RunRecord:
    scenario: str
    configuration: str
    metrics: RunMetrics | None
    skipped: str = ""  # why the run did not happen (e.g. Weave missing)
    error: str = ""  # the run happened but went wrong (timeout, agent failure)
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.skipped and not self.error


def run_scenario(
    scenario: Scenario,
    configuration: Configuration,
    work_dir: Path,
    cache_dir: Path,
    price_model: str = DEFAULT_PRICE_MODEL,
    timeout_s: float = RUN_TIMEOUT_S,
) -> RunRecord:
    if configuration.needs_weave and weave_version() is None:
        return RunRecord(scenario.name, configuration.name, None, skipped="Weave is not installed")
    started = time.monotonic()
    run_dir = work_dir / f"{scenario.name}--{configuration.name}"
    repo = prepare_repo(scenario.repo, run_dir / "repo", cache_dir)
    if configuration.needs_weave:
        setup_repo(repo)
    forge = Forge(scenario.run_config(repo, configuration, free_port()), run_id="eval")

    error = ""
    try:
        asyncio.run(asyncio.wait_for(forge.run_async(), timeout_s))
    except TimeoutError:
        error = f"timed out after {timeout_s:.0f}s"
    final = final_check(repo, scenario, run_dir / "final")
    metrics = compute_metrics(
        forge.collector.events, scenario.collision.entities, final, price_model
    )
    if metrics.agents_failed and not error:
        logs = forge.run_dir
        error = f"agents failed: {', '.join(metrics.agents_failed)} (logs: {logs})"
    return RunRecord(
        scenario.name,
        configuration.name,
        metrics,
        error=error,
        duration_s=time.monotonic() - started,
    )


def final_check(repo: Path, scenario: Scenario, dest: Path) -> FinalCheck:
    """Run the repo's tests and the scenario's acceptance tests on the final target branch."""
    export_tree(repo, TARGET_BRANCH, dest)
    tests = subprocess.run(scenario.verify, cwd=dest, capture_output=True, text=True, check=False)
    acceptance_ok, acceptance_output = True, ""
    if scenario.acceptance_dir.is_dir():
        shutil.copytree(scenario.acceptance_dir, dest / "_acceptance")
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "_acceptance"]
        result = subprocess.run(command, cwd=dest, capture_output=True, text=True, check=False)
        acceptance_ok, acceptance_output = result.returncode == 0, result.stdout + result.stderr
    output = (tests.stdout + tests.stderr)[-OUTPUT_TAIL:] + acceptance_output[-OUTPUT_TAIL:]
    return FinalCheck(tests.returncode == 0, acceptance_ok, output)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_matrix(
    scenarios: list[Scenario],
    configurations: list[Configuration],
    work_dir: Path,
    cache_dir: Path,
    price_model: str = DEFAULT_PRICE_MODEL,
) -> Iterator[RunRecord]:
    """Every scenario under every configuration, in order. Failures become error records."""
    for scenario in scenarios:
        for configuration in configurations:
            try:
                yield run_scenario(scenario, configuration, work_dir, cache_dir, price_model)
            except Exception as exc:  # one broken run must not stop the evaluation
                yield RunRecord(scenario.name, configuration.name, None, error=repr(exc))
