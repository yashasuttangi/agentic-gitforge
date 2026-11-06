"""Phase 6 done criterion, end to end: scenarios run under configurations and the results
are written by ``gitforge eval run``. Uses git merges and in-memory claims unless noted, so it
runs without Weave."""

from dataclasses import replace
from pathlib import Path

from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.eval.configs import ALL, NONE, WEAVE
from gitforge.eval.metrics import Stage
from gitforge.eval.runner import run_scenario
from gitforge.eval.scenarios import load_scenarios
from tests.conftest import requires_weave

SCENARIOS = Path(__file__).parents[2] / "eval/scenarios"
ALL_WITHOUT_WEAVE = replace(ALL, name="all-git", engine="git", coordinator="memory")


def scenario(name: str):  # type: ignore[no-untyped-def]
    [found] = load_scenarios(SCENARIOS, [name])
    return found


def test_stale_behavior_escapes_without_notices_and_is_caught_with_them(tmp_path: Path) -> None:
    s = scenario("stale-behavior")
    bare = run_scenario(s, NONE, tmp_path / "work", tmp_path / "cache")
    full = run_scenario(s, ALL_WITHOUT_WEAVE, tmp_path / "work", tmp_path / "cache")
    assert bare.ok and full.ok, (bare.error, full.error)
    assert bare.metrics is not None and full.metrics is not None
    assert (bare.metrics.first_stage, bare.metrics.final_ok) == (Stage.ESCAPED, False)
    assert bare.metrics.broken_landed == 1 and bare.metrics.stale_calls >= 1
    assert (full.metrics.first_stage, full.metrics.final_ok) == (Stage.DETECTED, True)
    assert (full.metrics.broken_landed, full.metrics.stale_calls) == (0, 0)


def test_hidden_dependency_is_caught_only_by_the_test_gate(tmp_path: Path) -> None:
    run = run_scenario(scenario("hidden-dependency"), ALL_WITHOUT_WEAVE, tmp_path, tmp_path)
    assert run.ok and run.metrics is not None, run.error
    assert (run.metrics.first_stage, run.metrics.final_ok) == (Stage.TESTS, True)
    assert (run.metrics.rework, run.metrics.notices_detected) == (1, 0)


@requires_weave
def test_weave_merges_what_git_conflicts_on(tmp_path: Path) -> None:
    s = scenario("same-file-additions")
    git_run = run_scenario(s, NONE, tmp_path / "git", tmp_path / "cache")
    weave_run = run_scenario(s, WEAVE, tmp_path / "weave", tmp_path / "cache")
    assert git_run.metrics is not None and weave_run.metrics is not None
    assert (git_run.metrics.first_stage, git_run.metrics.rework) == (Stage.CONFLICT, 1)
    assert (weave_run.metrics.first_stage, weave_run.metrics.rework) == (Stage.CLEAN, 0)
    assert git_run.metrics.final_ok and weave_run.metrics.final_ok


def test_eval_run_cli_writes_results(tmp_path: Path) -> None:
    out = tmp_path / "results"
    result = CliRunner().invoke(
        app,
        ["eval", "run", "--scenario", "independent", "--config", "none", "--no-matching",
         "--no-plots", "--out", str(out), "--scenarios-dir", str(SCENARIOS)],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    text = (out / "results.md").read_text()
    assert "| `independent` | sample-shop | clean ✓ |" in text
    assert (out / "results.json").exists()
