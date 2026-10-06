"""Replay perception over recorded sessions and compare with hand-checked context sets."""

import json
from pathlib import Path

import pytest

from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher
from gitforge.perception.replay import context_sets
from gitforge.proxy.calllog import read_calls
from tests.conftest import FIXTURES

SESSIONS = sorted(p for p in (FIXTURES / "sessions").iterdir() if (p / "expected.json").exists())


@pytest.mark.parametrize("session", SESSIONS, ids=lambda p: p.name)
def test_context_sets_match_expected(session: Path) -> None:
    expected = json.loads((session / "expected.json").read_text())
    index = FingerprintIndex.from_repo((session / expected["repo"]).resolve())
    results = context_sets(read_calls(session / "log.jsonl"), LineMatcher(index))

    actual = [r.entity_ids for r in results]
    assert len(actual) == len(expected["calls"])
    for number, (got, want) in enumerate(zip(actual, expected["calls"], strict=True), start=1):
        assert got == sorted(want), f"call {number}"
