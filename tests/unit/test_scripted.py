"""Scripted agent steps that need no proxy: conditions, branches, views, conflict resolution."""

import shutil
from pathlib import Path

import pytest

from gitforge.agents.scripted import ScriptedAgent, _claim_status
from gitforge.events.models import StalenessKind
from tests.conftest import SAMPLE_REPO

PRICE = "shop/pricing.py::calculate_price"


@pytest.fixture
def agent(tmp_path: Path) -> ScriptedAgent:
    workdir = tmp_path / "work"
    shutil.copytree(SAMPLE_REPO, workdir, ignore=shutil.ignore_patterns("__pycache__"))
    return ScriptedAgent("http://unused", workdir, tmp_path / "signals")


def test_conditions(agent: ScriptedAgent) -> None:
    assert not agent.holds({"notice": "calculate_price"})
    agent.notices.append((StalenessKind.PENDING, PRICE))
    assert agent.holds({"notice": "calculate_price"})
    assert agent.holds({"notice": PRICE, "kind": "pending"})
    assert not agent.holds({"notice": "calculate_price", "kind": "confirmed"})
    assert not agent.holds({"notice": "price"})  # whole names only

    agent.last_claim, agent.last_submit = "rejected", "REJECTED: tests failed ..."
    assert agent.holds({"claim": "rejected", "submit": "REJECTED"})
    assert not agent.holds({"claim": "claimed"})
    agent.signal("go")
    assert agent.holds({"signal": "go"}) and not agent.holds({"signal": "stop"})
    with pytest.raises(ValueError, match="unknown condition"):
        agent.holds({"noticed": "x"})


def test_if_runs_one_branch(agent: ScriptedAgent) -> None:
    agent.run([
        {"if": {"signal": "missing"},
         "then": [{"signal": "took-then"}],
         "else": [{"signal": "took-else"}]},
    ])  # fmt: skip
    assert (agent.signal_dir / "took-else").exists()
    assert not (agent.signal_dir / "took-then").exists()


def test_optional_wait_times_out_quietly(agent: ScriptedAgent) -> None:
    agent.wait("never", 0.05, optional=True)
    with pytest.raises(TimeoutError):
        agent.wait("never", 0.05)


def test_entity_view_shows_numbered_lines(agent: ScriptedAgent) -> None:
    text = agent.view({"file": "shop/pricing.py", "entity": "calculate_price"})
    first = text.splitlines()[1]
    assert text.startswith("Contents of shop/pricing.py (lines ")
    assert first.split("\t", 1)[1].startswith("def calculate_price(")
    assert "def calculate_tax" not in text
    with pytest.raises(ValueError, match="no entity"):
        agent.view({"file": "shop/pricing.py", "entity": "missing"})


CONFLICTED = """a
<<<<<<< ours
mine
||||||| base
original
=======
yours
>>>>>>> theirs
z
"""


@pytest.mark.parametrize(
    ("keep", "expected"),
    [("both", "a\nmine\nyours\nz\n"), ("ours", "a\nmine\nz\n"), ("theirs", "a\nyours\nz\n")],
)
def test_resolve_conflict_markers(agent: ScriptedAgent, keep: str, expected: str) -> None:
    (agent.workdir / "f.txt").write_text(CONFLICTED)
    agent.resolve("f.txt", keep)
    assert (agent.workdir / "f.txt").read_text() == expected


def test_claim_status() -> None:
    assert _claim_status(None) == "unavailable"
    assert _claim_status("x is already claimed by dev-1. Coordinate...") == "rejected"
    assert _claim_status("Claimed x.") == "claimed"
