"""Claim service and MCP endpoint (no network, in-memory coordinator)."""

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import ClaimAcquired, ClaimRejected, ClaimReleased
from gitforge.intent.claims import ClaimService, ClaimStatus, EntityNotFound, resolve_entity
from gitforge.intent.coordinator import InMemoryCoordinator
from gitforge.mcp.server import SUPPORTED_PROTOCOL_VERSIONS, McpServer
from gitforge.mcp.tools import CLAIM_TOOLS, build_server
from gitforge.perception.service import PerceptionService
from gitforge.staleness.engine import StalenessEngine

PRICE = "shop/pricing.py::calculate_price"


Setup = tuple[ClaimService, StalenessEngine, EventCollector, McpServer, Any]


@pytest.fixture
def setup(sample_repo: Path) -> Setup:
    bus = EventBus()
    events = EventCollector(bus)
    engine = StalenessEngine(bus)
    perception = PerceptionService()
    for agent in ("dev-1", "dev-2"):
        engine.add_agent(agent)
        perception.add_agent(agent, sample_repo)
    service = ClaimService(InMemoryCoordinator(), engine, bus)

    def resolve(agent: str, file: str, name: str) -> str:
        return resolve_entity(perception, agent, file, name)

    return service, engine, events, build_server(service, resolve), resolve


def rpc(server: McpServer, agent: str, method: str, params: Any = None, id: int = 1) -> Any:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return server.handle(agent, message)


def call(server: McpServer, agent: str, tool: str, **args: str) -> tuple[str, bool]:
    result = rpc(server, agent, "tools/call", {"name": tool, "arguments": args})["result"]
    return result["content"][0]["text"], result["isError"]


# --- claim service ---------------------------------------------------------------


def test_claim_lifecycle_and_events(setup: Any) -> None:
    service, engine, events, _, _ = setup
    engine.update_context("dev-1", {PRICE: "v1"})

    first = service.claim("dev-2", PRICE)
    assert (first.status, first.watchers) == (ClaimStatus.CLAIMED, ["dev-1"])
    assert service.claim("dev-2", PRICE).status is ClaimStatus.ALREADY_HELD
    rejected = service.claim("dev-1", PRICE)
    assert (rejected.status, rejected.holders) == (ClaimStatus.REJECTED, ["dev-2"])
    assert service.active_claims() == {PRICE: "dev-2"}

    assert not service.release("dev-1", PRICE)
    assert service.release_all("dev-2") == [PRICE]
    assert service.active_claims() == {}
    assert len(events.of(ClaimAcquired)) == 1
    assert len(events.of(ClaimRejected)) == 1
    assert len(events.of(ClaimReleased)) == 1


def test_resolve_entity_names_and_paths(setup: Any, sample_repo: Path) -> None:
    resolve = setup[4]
    assert resolve("dev-1", "shop/cart.py", "Cart.add_item") == "shop/cart.py::Cart.add_item"
    assert resolve("dev-1", "shop/cart.py", "add_item") == "shop/cart.py::Cart.add_item"
    absolute = str(sample_repo / "shop/pricing.py")
    assert resolve("dev-1", absolute, "calculate_price") == PRICE
    with pytest.raises(EntityNotFound, match="not found"):
        resolve("dev-1", "shop/pricing.py", "nope")
    with pytest.raises(EntityNotFound, match="outside your workspace"):
        resolve("dev-1", "/etc/hosts", "x")


# --- MCP protocol ----------------------------------------------------------------


def test_initialize_and_tools_list(setup: Any) -> None:
    server = setup[3]
    init = rpc(server, "dev-1", "initialize", {"protocolVersion": "2025-03-26"})["result"]
    assert init["protocolVersion"] == "2025-03-26"
    assert init["serverInfo"]["name"] == "gitforge"
    unknown = rpc(server, "dev-1", "initialize", {"protocolVersion": "1999-01-01"})["result"]
    assert unknown["protocolVersion"] == SUPPORTED_PROTOCOL_VERSIONS[0]
    tools = rpc(server, "dev-1", "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == list(CLAIM_TOOLS)  # no submit_work without a queue
    assert rpc(server, "dev-1", "ping")["result"] == {}


def test_notifications_and_errors(setup: Any) -> None:
    server = setup[3]
    assert server.handle("dev-1", {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert rpc(server, "dev-1", "resources/list")["error"]["code"] == -32601
    assert server.handle("dev-1", {"id": 1})["error"]["code"] == -32600
    missing = rpc(server, "dev-1", "tools/call", {"name": "claim_entity", "arguments": {}})
    assert missing["error"]["code"] == -32602


def test_claim_tools_over_mcp(setup: Any) -> None:
    _, engine, _, server, _ = setup
    engine.update_context("dev-1", {PRICE: "v1"})

    text, is_error = call(server, "dev-2", "claim_entity", file_path="shop/pricing.py",
                          entity_name="calculate_price")  # fmt: skip
    assert not is_error
    assert text == f"Claimed {PRICE}. Note: dev-1 has this code in context and will be warned."

    text, _ = call(server, "dev-1", "claim_entity", file_path="shop/pricing.py",
                   entity_name="calculate_price")  # fmt: skip
    assert "already claimed by dev-2" in text

    text, _ = call(server, "dev-1", "list_claims", file_path="shop/pricing.py")
    assert text == f"{PRICE} (claimed by dev-2)"

    text, is_error = call(server, "dev-2", "claim_entity", file_path="shop/pricing.py",
                          entity_name="missing")  # fmt: skip
    assert is_error and "not found" in text

    text, _ = call(server, "dev-2", "release_entity", file_path="shop/pricing.py",
                   entity_name="calculate_price")  # fmt: skip
    assert text == f"Released {PRICE}."


def test_submit_work_tool_only_with_a_queue(setup: Setup) -> None:
    service, _, _, _, resolve = setup
    submitted: list[tuple[str, str]] = []

    def submit(agent: str, message: str) -> str:
        submitted.append((agent, message))
        return "ACCEPTED: merged into main as abc; tests passed."

    server = build_server(service, resolve, submit=submit)
    names = [t["name"] for t in rpc(server, "dev-1", "tools/list")["result"]["tools"]]
    assert names[-1] == "submit_work"
    text, is_error = call(server, "dev-1", "submit_work", message="Add discount")
    assert (text, is_error) == ("ACCEPTED: merged into main as abc; tests passed.", False)
    assert submitted == [("dev-1", "Add discount")]


def test_claims_off_offers_only_submit_work(setup: Setup) -> None:
    _, _, _, _, resolve = setup
    server = build_server(None, resolve, submit=lambda agent, message: "ACCEPTED")
    names = [t["name"] for t in rpc(server, "dev-1", "tools/list")["result"]["tools"]]
    assert names == ["submit_work"]
    instructions = rpc(server, "dev-1", "initialize", {"protocolVersion": "2025-06-18"})
    assert "claim" not in instructions["result"]["instructions"]
    error = rpc(server, "dev-1", "tools/call", {"name": "claim_entity", "arguments": {}})
    assert "unknown tool" in error["error"]["message"]


def test_claims_without_notices_promise_no_warnings(setup: Setup) -> None:
    _, engine, _, _, _ = setup
    service = ClaimService(InMemoryCoordinator(), engine, EventBus(), announce_watchers=False)
    engine.update_context("dev-1", {PRICE: "v1"})
    assert service.claim("dev-2", PRICE).watchers == []


def test_tools_are_limited_per_agent(setup: Setup) -> None:
    service, _, _, _, resolve = setup
    allowed = {"dev-1": ("claim_entity",), "qa": ()}
    server = build_server(service, resolve, submit=lambda a, m: "ok",
                          access=lambda agent: allowed.get(agent))  # fmt: skip
    names = [t["name"] for t in rpc(server, "dev-1", "tools/list")["result"]["tools"]]
    assert names == ["claim_entity"]
    assert rpc(server, "qa", "tools/list")["result"]["tools"] == []
    denied = rpc(server, "dev-1", "tools/call", {"name": "submit_work", "arguments": {}})
    assert "unknown tool" in denied["error"]["message"]
    everything = [t["name"] for t in rpc(server, "other", "tools/list")["result"]["tools"]]
    assert "submit_work" in everything  # None from access: no limit


def test_wait_and_deferred_release_over_mcp(setup: Setup) -> None:
    service, _, _, _, resolve = setup
    unlanded = {("dev-2", PRICE)}
    service.has_unlanded_change = lambda agent, entity: (agent, entity) in unlanded
    server = build_server(service, resolve)
    args = {"file_path": "shop/pricing.py", "entity_name": "calculate_price"}

    text, _ = call(server, "dev-2", "wait_for_release", **args)
    assert text == f"GRANTED: you now hold the claim on {PRICE}."  # it was free
    text, _ = call(server, "dev-1", "claim_entity", **args)
    assert "Call wait_for_release to wait for it" in text

    waited: list[str] = []

    def wait() -> None:
        waited.append(call(server, "dev-1", "wait_for_release", **args)[0])

    thread = threading.Thread(target=wait)
    thread.start()
    while service.waits() != {"dev-1": PRICE}:
        time.sleep(0.01)
    text, _ = call(server, "dev-2", "release_entity", **args)
    assert text.startswith(f"{PRICE} stays claimed by you until your change to it lands")
    assert "dev-1 will then get it" in text

    unlanded.clear()
    assert service.settle() == [PRICE]
    thread.join(5)
    assert waited == [f"GRANTED: you now hold the claim on {PRICE} (dev-2 released it)."]


def test_describe_wait_outcomes() -> None:
    from gitforge.events.models import WaitOutcome
    from gitforge.intent.claims import WaitResult
    from gitforge.mcp.tools import describe_wait

    timed_out = describe_wait(WaitResult(WaitOutcome.TIMED_OUT, PRICE, ["dev-2"], waited_s=300))
    assert timed_out.startswith(f"TIMED OUT: {PRICE} is still claimed by dev-2 after 300s.")
    deadlock = describe_wait(WaitResult(WaitOutcome.DEADLOCK, PRICE, ["dev-1"], ["dev-2", "dev-1"]))
    assert "you -> dev-1 -> you each wait for an entity the next one holds" in deadlock
    cancelled = describe_wait(WaitResult(WaitOutcome.CANCELLED, PRICE))
    assert cancelled.startswith("CANCELLED: the run is ending.")
    granted = describe_wait(WaitResult(WaitOutcome.GRANTED, PRICE, ["dev-2"]), "Updated.")
    assert granted == f"GRANTED: you now hold the claim on {PRICE} (dev-2 released it). Updated."


def test_instructions_say_agents_run_unattended() -> None:
    from gitforge.agents.roles import load_roles
    from gitforge.mcp.tools import INSTRUCTIONS

    for text in (INSTRUCTIONS, load_roles()["dev"].instructions):
        assert "never stop to ask for input" in text
        assert "wait_for_release" in text
