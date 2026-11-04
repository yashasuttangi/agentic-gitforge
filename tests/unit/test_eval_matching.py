"""Labeled prompts for perception accuracy: labels by construction, and scoring."""

from pathlib import Path

from gitforge.entities.parser import parse_source
from gitforge.eval.matching import (
    VIEWS,
    Score,
    SourceFile,
    labeled_prompts,
    score_prompts,
    score_recorded_sessions,
)
from tests.conftest import FIXTURES, SAMPLE_REPO

SOURCE = """class Box:
    size: int = 1

    def grow(self, by: int) -> None:
        self.size = self.size + by
        print("grew by", by)


def helper() -> int:
    return 42
"""


def test_label_rule_counts_own_non_blank_lines() -> None:
    records = parse_source(SOURCE.encode(), "m.py")
    file = SourceFile("m.py", SOURCE.splitlines(), records)
    own = file.own_lines()
    assert own["m.py::Box"] == [1, 2]  # header and attribute; the method owns its lines
    assert own["m.py::Box.grow"] == [4, 5, 6]
    assert file.truth(range(4, 6)) == {"m.py::Box.grow"}  # 2 of 3 lines
    assert file.truth([4]) == frozenset()  # 1 of 3 lines
    assert file.truth(range(1, 11)) == {"m.py::Box", "m.py::Box.grow", "m.py::helper"}


def test_prompts_cover_every_view_and_are_deterministic() -> None:
    prompts = labeled_prompts("shop", SAMPLE_REPO)
    assert {p.view for p in prompts} == set(VIEWS)
    assert prompts == labeled_prompts("shop", SAMPLE_REPO)
    assert all(not p.truth for p in prompts if p.view == "mention")
    assert all(p.truth for p in prompts if p.view in ("whole-file", "entity"))


def test_scores_on_the_sample_shop() -> None:
    prompts = labeled_prompts("shop", SAMPLE_REPO)
    scores = score_prompts(prompts, {"shop": SAMPLE_REPO})
    assert scores[("shop", "whole-file")].recall == 1.0
    assert scores[("shop", "entity")].recall == 1.0
    assert scores[("shop", "mention")].fp == 0
    assert scores[("shop", "grep")].recall == 0.0  # known gap: grep prefixes are not stripped


def test_score_arithmetic_and_recorded_sessions() -> None:
    score = Score()
    score.add({"a", "b"}, {"b", "c"})
    assert (score.tp, score.fp, score.fn, score.precision, score.recall) == (1, 1, 1, 0.5, 0.5)
    assert Score().precision is None
    recorded = score_recorded_sessions(FIXTURES / "sessions")
    assert recorded.prompts >= 4 and recorded.recall == 1.0


def test_empty_repo_has_no_prompts(tmp_path: Path) -> None:
    assert labeled_prompts("empty", tmp_path) == []
