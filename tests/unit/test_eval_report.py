"""Results tables and JSON from hand-made run records."""

import json
from pathlib import Path

import pytest

from gitforge.eval.configs import ALL, NONE
from gitforge.eval.matching import Score
from gitforge.eval.metrics import FinalCheck, compute_metrics
from gitforge.eval.report import Results, to_json, to_markdown, write_results
from gitforge.eval.runner import RunRecord
from gitforge.eval.scenarios import load_scenarios
from gitforge.events.models import NoticeDelivered, StalenessKind

SCENARIOS = Path(__file__).parents[2] / "eval/scenarios"
E = "shop/pricing.py::apply_discount"


def results() -> Results:
    [scenario] = load_scenarios(SCENARIOS, ["stale-behavior"])
    told = NoticeDelivered(agent_id="dev-1", call_id="c", kind=StalenessKind.CONFIRMED,
                           entity_id=E, new_version="v")  # fmt: skip
    records = [
        RunRecord(scenario.name, "none", compute_metrics([], [E], FinalCheck(False, True))),
        RunRecord(scenario.name, "all", compute_metrics([told], [E], FinalCheck(True, True))),
    ]
    matching = {("sample-shop", "entity"): Score(10, 9, 1, 0)}
    return Results(
        [NONE, ALL], [scenario], records, matching, Score(4, 17, 0, 0), "claude-haiku-5-5"
    )


def test_markdown_tables() -> None:
    text = to_markdown(results())
    assert "| `none` | · | · | · | · | · | 1 | 0/1 |" in text
    assert "| `all` | · | 1 | · | · | · | · | 1/1 |" in text
    assert "| `stale-behavior` | sample-shop | escaped ✗ broken | detected ✓ |" in text
    assert "| `entity` | sample-shop | 10 | 0.90 | 1.00 | 1 | 0 |" in text
    assert "precision 1.00, recall 1.00" in text


def test_json_and_files_are_reproducible(tmp_path: Path) -> None:
    data = to_json(results())
    assert data["totals"]["all"]["stages"]["detected"] == 1
    assert json.loads(json.dumps(data))["totals"] == data["totals"]
    first = [p.read_bytes() for p in write_results(results(), tmp_path / "a")]
    second = [p.read_bytes() for p in write_results(results(), tmp_path / "b")]
    assert first == second


def test_plots_are_reproducible(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    from gitforge.eval.plots import write_plots

    first = [p.read_bytes() for p in write_plots(results(), tmp_path / "a")]
    second = [p.read_bytes() for p in write_plots(results(), tmp_path / "b")]
    assert len(first) == 3 and first == second
    assert b"<svg" in first[0]
