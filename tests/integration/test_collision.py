"""Phase 2 done criterion, deterministic version: a two-agent collision produces a notice,
and the second agent's next call contains it (DEVELOPMENT.md §8)."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from gitforge.config import AgentConfig, MergeSettings, RunConfig
from gitforge.events.models import StalenessKind
from gitforge.forge import Forge
from gitforge.proxy.fake_upstream import handle_request
from gitforge.staleness.notices import OPEN_TAG
from tests.conftest import edit_file, git, numbered

PRICING = "shop/pricing.py"


class RecordingUpstream:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/messages":
            self.bodies.append(json.loads(request.content))
        return handle_request(request)


class Agent:
    """Minimal stand-in for an agent loop: growing history, one model call per step."""

    def __init__(self, client: TestClient, agent_id: str, worktree: Path) -> None:
        self.client, self.agent_id, self.worktree = client, agent_id, worktree
        self.messages: list[dict[str, Any]] = []

    def call(self, text: str, files: tuple[str, ...] = ()) -> None:
        parts = [text, *(numbered((self.worktree / f).read_text()) for f in files)]
        self.messages.append({"role": "user", "content": "\n\n".join(parts)})
        response = self.client.post(
            f"/agents/{self.agent_id}/v1/messages",
            json={"model": "m", "max_tokens": 10, "messages": self.messages},
        )
        assert response.status_code == 200
        self.messages.append({"role": "assistant", "content": response.json()["content"]})


@pytest.fixture
def forge(git_repo: Path) -> Iterator[Forge]:
    agents = tuple(AgentConfig(id=i, task="t", preset="claude-code") for i in ("dev-1", "dev-2"))
    config = RunConfig(
        repo=git_repo, agents=agents, coordinator="memory", merge=MergeSettings(engine="git")
    )
    forge = Forge(config, run_id="test")
    forge.prepare()
    yield forge
    forge.shutdown()


def _last_block(body: dict[str, Any]) -> str:
    content = body["messages"][-1]["content"]
    return content if isinstance(content, str) else str(content[-1].get("text", ""))


def test_pending_collision_notice_reaches_next_call(forge: Forge) -> None:
    upstream = RecordingUpstream()
    dev1_tree = forge.agent_worktrees["dev-1"].path
    dev2_tree = forge.agent_worktrees["dev-2"].path

    with TestClient(forge.build_app(httpx.MockTransport(upstream))) as client:
        dev1 = Agent(client, "dev-1", dev1_tree)
        dev1.call("Add a loyalty discount to orders.", files=(PRICING,))

        # dev-2 changes calculate_price, which dev-1 has seen.
        edit_file(dev2_tree / PRICING, "gross = unit_price * quantity",
                  "gross = unit_price * quantity * 1.1")  # fmt: skip
        forge.on_file_changed("dev-2", PRICING)  # what the watcher does

        dev1.call("Continue.")

    first, second = upstream.bodies
    assert OPEN_TAG not in json.dumps(first)
    notice = _last_block(second)
    assert notice.startswith(OPEN_TAG)
    assert "`shop/pricing.py::calculate_price` is being changed by agent dev-2" in notice
    assert "+    gross = unit_price * quantity * 1.1" in notice

    rows = forge.db.query("SELECT kind, agent_id, cause_agent_id, notified FROM staleness_events")
    assert [tuple(r) for r in rows] == [("pending", "dev-1", "dev-2", 1)]


def test_confirmed_notice_after_target_branch_commit(forge: Forge, git_repo: Path) -> None:
    upstream = RecordingUpstream()
    dev1_tree = forge.agent_worktrees["dev-1"].path

    edit_file(git_repo / PRICING, "return round_money(amount * TAX_RATES[region])",
              "return round_money(amount * TAX_RATES[region] + 0.001)")  # fmt: skip
    git(git_repo, "commit", "-qam", "Round tax up")
    assert forge.monitor is not None
    forge.monitor.poll()

    with TestClient(forge.build_app(httpx.MockTransport(upstream))) as client:
        Agent(client, "dev-1", dev1_tree).call("Check the tax code.", files=(PRICING,))

    notice = _last_block(upstream.bodies[0])
    assert "`shop/pricing.py::calculate_tax` was changed on the target branch" in notice
    rows = forge.db.query("SELECT kind, cause_agent_id, notified FROM staleness_events")
    assert [tuple(r) for r in rows] == [(StalenessKind.CONFIRMED.value, None, 1)]


def test_notices_off_records_staleness_without_injecting(git_repo: Path) -> None:
    """``layers.notices: false``: the same collision is detected and measured, not delivered."""
    from gitforge.config import LayerSettings
    from gitforge.events.models import ModelCallPerceived, NoticeDelivered, StalenessDetected

    agents = tuple(AgentConfig(id=i, task="t", preset="claude-code") for i in ("dev-1", "dev-2"))
    config = RunConfig(
        repo=git_repo, agents=agents, coordinator="memory", merge=MergeSettings(engine="git"),
        layers=LayerSettings(notices=False),
    )  # fmt: skip
    forge = Forge(config, run_id="test")
    forge.prepare()
    try:
        upstream = RecordingUpstream()
        with TestClient(forge.build_app(httpx.MockTransport(upstream))) as client:
            dev1 = Agent(client, "dev-1", forge.agent_worktrees["dev-1"].path)
            dev1.call("Add a loyalty discount to orders.", files=(PRICING,))
            dev2_pricing = forge.agent_worktrees["dev-2"].path / PRICING
            edit_file(
                dev2_pricing, "gross = unit_price * quantity", "gross = unit_price * quantity * 1.1"
            )
            forge.on_file_changed("dev-2", PRICING)
            dev1.call("Continue.")
            dev1.call("Continue.")
    finally:
        forge.shutdown()

    assert all(OPEN_TAG not in json.dumps(body) for body in upstream.bodies)
    assert not forge.collector.of(NoticeDelivered)
    assert [e.kind for e in forge.collector.of(StalenessDetected)] == [StalenessKind.PENDING]
    stale = [e.stale for e in forge.collector.of(ModelCallPerceived)]
    assert stale == [[], ["shop/pricing.py::calculate_price"], ["shop/pricing.py::calculate_price"]]


def test_delivered_notice_leaves_no_uninformed_staleness(forge: Forge) -> None:
    from gitforge.events.models import ModelCallPerceived

    dev1_tree = forge.agent_worktrees["dev-1"].path
    with TestClient(forge.build_app(httpx.MockTransport(RecordingUpstream()))) as client:
        dev1 = Agent(client, "dev-1", dev1_tree)
        dev1.call("Read pricing.", files=(PRICING,))
        dev2_pricing = forge.agent_worktrees["dev-2"].path / PRICING
        edit_file(
            dev2_pricing, "gross = unit_price * quantity", "gross = unit_price * quantity * 1.1"
        )
        forge.on_file_changed("dev-2", PRICING)
        dev1.call("Continue.")  # carries the notice, so the agent is informed
    assert [e.stale for e in forge.collector.of(ModelCallPerceived)] == [[], []]
