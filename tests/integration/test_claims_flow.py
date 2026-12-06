"""Claims through the proxy's MCP route reach the staleness engine (predicted warnings)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from gitforge.config import AgentConfig, MergeSettings, RunConfig
from gitforge.forge import Forge
from tests.conftest import requires_weave
from tests.integration.test_collision import PRICING, Agent, RecordingUpstream, _last_block

PRICE = "shop/pricing.py::calculate_price"


@pytest.fixture(params=["memory", pytest.param("weave", marks=requires_weave)])
def forge(request: pytest.FixtureRequest, git_repo: Path) -> Iterator[Forge]:
    agents = tuple(AgentConfig(id=i, task="t", preset="claude-code") for i in ("dev-1", "dev-2"))
    config = RunConfig(
        repo=git_repo, agents=agents, coordinator=request.param, merge=MergeSettings(engine="git")
    )
    forge = Forge(config, run_id="test")
    forge.prepare()
    yield forge
    forge.shutdown()


def mcp(client: TestClient, agent: str, tool: str, **args: str) -> str:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": tool, "arguments": args}}  # fmt: skip
    response = client.post(f"/agents/{agent}/mcp", json=message)
    assert response.status_code == 200
    result: dict[str, Any] = response.json()["result"]
    return str(result["content"][0]["text"])


def test_claim_warns_agents_that_have_the_code_in_context(forge: Forge) -> None:
    upstream = RecordingUpstream()
    with TestClient(forge.build_app(httpx.MockTransport(upstream))) as client:
        dev1 = Agent(client, "dev-1", forge.agent_worktrees["dev-1"].path)
        dev1.call("Add a loyalty discount.", files=(PRICING,))

        text = mcp(client, "dev-2", "claim_entity", file_path=PRICING,
                   entity_name="calculate_price")  # fmt: skip
        assert text.startswith(f"Claimed {PRICE}. Note: dev-1 has this code in context")

        dev1.call("Continue.")
        rejected = mcp(client, "dev-1", "claim_entity", file_path=PRICING,
                       entity_name="calculate_price")  # fmt: skip
        assert "already claimed by dev-2" in rejected

    notice = _last_block(upstream.bodies[1])
    assert f"`{PRICE}` has been claimed by agent dev-2" in notice
    rows = forge.db.query("SELECT kind, agent_id, cause_agent_id, notified FROM staleness_events")
    assert [tuple(r) for r in rows] == [("predicted", "dev-1", "dev-2", 1)]
    assert forge.claims.active_claims() == {PRICE: "dev-2"}


def test_claims_released_at_shutdown(forge: Forge) -> None:
    with TestClient(forge.build_app(httpx.MockTransport(RecordingUpstream()))) as client:
        mcp(client, "dev-2", "claim_entity", file_path=PRICING, entity_name="calculate_price")
    forge.shutdown()
    assert forge.claims.active_claims() == {}
    assert forge.claims.coordinator.holders(PRICE) == set()


def test_mcp_route_http_behavior(forge: Forge) -> None:
    with TestClient(forge.build_app(httpx.MockTransport(RecordingUpstream()))) as client:
        assert client.get("/agents/dev-1/mcp").status_code == 405
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        assert client.post("/agents/dev-1/mcp", json=note).status_code == 202
        assert client.post("/agents/dev-1/mcp", content=b"{not json").status_code == 400


def test_coordination_tools_by_role(git_repo: Path, tmp_path: Path) -> None:
    from dataclasses import replace

    from gitforge.config import CoordinationSettings

    agents = tuple(AgentConfig(id=i, task="t", preset="claude-code") for i in ("dev-1", "dev-2"))
    coordinator = AgentConfig(id="coordinator", task="-", role="coordinator", preset="claude-code")
    config = RunConfig(repo=git_repo, agents=agents, coordinator="memory",
                       merge=MergeSettings(engine="git"))  # fmt: skip
    plain = Forge(config, run_id="plain")
    coordinated = Forge(
        replace(config, coordination=CoordinationSettings(coordinator=coordinator)), run_id="c"
    )

    def tools(forge: Forge, agent: str) -> list[str]:
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        return [t["name"] for t in forge.mcp.handle(agent, message)["result"]["tools"]]  # type: ignore[index]

    assert "request_coordination" not in tools(plain, "dev-1")
    assert "request_coordination" in tools(coordinated, "dev-1")
    assert "resolve_case" not in tools(coordinated, "dev-1")
    assert tools(coordinated, "coordinator") == ["list_claims", "resolve_case"]
    for forge in (plain, coordinated):
        forge.db.close()
