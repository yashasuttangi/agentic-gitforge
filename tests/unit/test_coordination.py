"""Coordination cases: grouping, decisions, claim changes and fallbacks (no agents run)."""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from gitforge.coordination.cases import (
    DEADLOCK,
    REQUEST,
    TIMEOUT,
    Case,
    CoordinationService,
    Request,
)
from gitforge.coordination.mailbox import Mailbox, Message, render_messages
from gitforge.coordination.prompt import MAX_DIFF_CHARS, AgentSnapshot, render_case
from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import CoordinationDecided, CoordinationStarted, WaitOutcome
from gitforge.intent.claims import ClaimService
from gitforge.intent.coordinator import InMemoryCoordinator
from gitforge.mcp.server import ToolError
from gitforge.staleness.engine import StalenessEngine

PRICE = "shop/pricing.py::calculate_price"
TAX = "shop/pricing.py::calculate_tax"
AGENTS = ("dev-1", "dev-2", "dev-3", "dev-4")


class Setup:
    def __init__(self, launch: Callable[["Setup", Case], None]) -> None:
        self.bus = EventBus()
        self.events = EventCollector(self.bus)
        engine = StalenessEngine(self.bus)
        for agent in AGENTS:
            engine.add_agent(agent)
        self.claims = ClaimService(InMemoryCoordinator(), engine, self.bus)
        self.mailbox = Mailbox()
        self.cases: list[Case] = []

        def run(case: Case) -> None:
            self.cases.append(case)
            launch(self, case)

        self.service = CoordinationService(
            self.claims,
            self.mailbox,
            self.bus,
            launch=run,
            agents=AGENTS,
            on_granted=lambda agent, entity: f"[{agent}'s workspace updated for {entity}]",
            answer_timeout_s=10,
        )

    def escalate_async(self, request: Request) -> Callable[[], str]:
        answers: list[str] = []
        thread = threading.Thread(target=lambda: answers.append(self.service.escalate(request)))
        thread.start()

        def join() -> str:
            thread.join(10)
            assert answers, "no answer"
            return answers[0]

        return join


def _until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def test_deadlock_decided_by_taking_a_claim_away() -> None:
    def launch(s: Setup, case: Case) -> None:
        text = s.service.decide(
            {
                "summary": "dev-1 goes first; dev-2 continues after it lands.",
                "messages": {
                    "dev-1": "Finish calculate_tax and calculate_price, then submit.",
                    "dev-2": "Undo your calculate_tax edit and wait for calculate_price.",
                },
                "release": [{"agent": "dev-2", "entity": TAX}],
            }
        )
        assert f"Took {TAX} away from dev-2 (now held by dev-1)." in text

    s = Setup(launch)
    s.claims.claim("dev-1", PRICE)
    s.claims.claim("dev-2", TAX)
    granted: list[Any] = []
    waiter = threading.Thread(target=lambda: granted.append(s.claims.wait_for("dev-1", TAX, 10)))
    waiter.start()
    _until(lambda: s.claims.waits() == {"dev-1": TAX})
    assert s.claims.wait_for("dev-2", PRICE, 10).status is WaitOutcome.DEADLOCK

    answer = s.service.escalate(
        Request("dev-2", DEADLOCK, frozenset({"dev-1", "dev-2"}), "cycle", PRICE)
    )
    waiter.join(10)
    assert granted[0].status is WaitOutcome.GRANTED  # dev-1's own wait returned
    assert answer.startswith("COORDINATOR (case-1): dev-1 goes first;")
    assert f"Your claim on {TAX} was taken away: leave it to dev-1." in answer
    instruction = "Undo your calculate_tax edit and wait for calculate_price."
    assert answer.endswith(f"Instruction: {instruction}")
    assert s.claims.active_claims() == {PRICE: "dev-1", TAX: "dev-1"}
    assert s.mailbox.pending("dev-1") == [
        Message("case-1", "Finish calculate_tax and calculate_price, then submit.")
    ]
    [decided] = s.events.of(CoordinationDecided)
    assert (decided.decided_by, decided.releases) == ("coordinator", [f"dev-2:{TAX}"])


def test_grant_to_a_requester_updates_its_workspace() -> None:
    def launch(s: Setup, case: Case) -> None:
        s.service.decide(
            {
                "summary": "dev-1 takes over calculate_price.",
                "messages": {"dev-1": "Go ahead.", "dev-2": "Stop editing calculate_price."},
                "release": [{"agent": "dev-2", "entity": PRICE}],
                "grant": [{"agent": "dev-1", "entity": PRICE}],
            }
        )

    s = Setup(launch)
    s.claims.claim("dev-2", PRICE)
    answer = s.service.escalate(
        Request("dev-1", TIMEOUT, frozenset({"dev-1", "dev-2"}), "held 300s", PRICE)
    )
    assert f"You now hold the claim on {PRICE}." in answer
    assert f"[dev-1's workspace updated for {PRICE}]" in answer
    assert s.claims.active_claims() == {PRICE: "dev-1"}
    assert [m.text for m in s.mailbox.take("dev-2")] == ["Stop editing calculate_price."]


def test_no_decision_falls_back_to_default_advice() -> None:
    s = Setup(lambda s, case: None)  # the coordinator exits without resolve_case
    s.claims.claim("dev-2", PRICE)
    answer = s.service.escalate(
        Request("dev-1", TIMEOUT, frozenset({"dev-1", "dev-2"}), "held", PRICE)
    )
    assert answer.startswith("COORDINATOR (case-1): The coordinator made no decision")
    assert "Instruction: No coordinator decision." in answer
    assert f"{PRICE} is still held by dev-2" in answer
    [decided] = s.events.of(CoordinationDecided)
    assert decided.decided_by == "fallback"


def test_overlapping_requests_share_one_case() -> None:
    release_first = threading.Event()

    def launch(s: Setup, case: Case) -> None:
        if case.id == "case-1":
            release_first.wait(10)
            s.service.decide({"summary": "first", "messages": {"dev-1": "ok"}})
            return
        s.service.decide(
            {"summary": "second", "messages": {"dev-2": "you first", "dev-4": "after dev-2"}}
        )

    s = Setup(launch)
    first = s.escalate_async(Request("dev-1", REQUEST, frozenset({"dev-1"}), "a"))
    _until(lambda: len(s.cases) == 1)
    second = s.escalate_async(Request("dev-2", REQUEST, frozenset({"dev-2", "dev-3"}), "b"))
    third = s.escalate_async(Request("dev-4", REQUEST, frozenset({"dev-3", "dev-4"}), "c"))
    _until(lambda: len(s.events.events) >= 4)  # both queued behind case-1
    release_first.set()

    assert first().endswith("Instruction: ok")
    assert second().endswith("Instruction: you first")
    assert third().endswith("Instruction: after dev-2")
    assert [c.agents for c in s.cases] == [["dev-1"], ["dev-2", "dev-3", "dev-4"]]
    assert [e.case_id for e in s.events.of(CoordinationStarted)] == ["case-1", "case-2"]


def test_invalid_decisions_are_refused() -> None:
    errors: list[str] = []

    def launch(s: Setup, case: Case) -> None:
        for bad in (
            {"messages": {"dev-1": "x"}},
            {"summary": "s", "messages": {"nobody": "x"}},
            {"summary": "s", "messages": {}},
            {"summary": "s", "messages": {"dev-1": "x"}, "release": [{"agent": "dev-1"}]},
            {
                "summary": "s",
                "messages": {"dev-1": "x"},
                "release": [{"agent": "dev-1", "entity": PRICE}],
            },
            {
                "summary": "s",
                "messages": {"dev-1": "x"},
                "grant": [{"agent": "dev-1", "entity": "nope"}],
            },
        ):
            with pytest.raises(ToolError) as caught:
                s.service.decide(bad)
            errors.append(str(caught.value))
        s.service.decide({"summary": "s", "messages": {"dev-1": "x"}})
        with pytest.raises(ToolError, match="already decided"):
            s.service.decide({"summary": "s", "messages": {"dev-1": "x"}})

    s = Setup(launch)
    s.claims.claim("dev-2", PRICE)
    s.service.escalate(Request("dev-1", REQUEST, frozenset({"dev-1"}), "r"))
    assert "summary is required" in errors[0]
    assert "unknown agents in messages: ['nobody']" in errors[1]
    assert "missing: ['dev-1']" in errors[2]
    assert "needs an agent and an entity" in errors[3]
    assert "dev-1 does not hold" in errors[4] and "held by dev-2" in errors[4]
    assert "not an entity id" in errors[5]
    with pytest.raises(ToolError, match="no open case"):
        s.service.decide({"summary": "late", "messages": {"dev-1": "x"}})


def test_stop_answers_waiting_requests() -> None:
    started = threading.Event()

    def launch(s: Setup, case: Case) -> None:
        started.set()
        time.sleep(0.5)

    s = Setup(launch)
    s.escalate_async(Request("dev-1", REQUEST, frozenset({"dev-1"}), "a"))
    started.wait(5)
    queued = s.escalate_async(Request("dev-1", REQUEST, frozenset({"dev-1"}), "b"))
    _until(lambda: len(s.service._pending) == 1)
    s.service.stop()
    assert queued().startswith("CANCELLED: the run is ending")
    assert s.service.escalate(Request("dev-2", REQUEST, frozenset(), "c")).startswith("CANCELLED")


def test_render_case_and_messages() -> None:
    case = Case(
        "case-3",
        [
            Request("dev-2", DEADLOCK, frozenset({"dev-1", "dev-2"}), "Cycle.", PRICE),
            Request("dev-3", REQUEST, frozenset({"dev-3"}), "My task contradicts dev-1's."),
        ],
    )
    agents = [
        AgentSnapshot("dev-1", "Add a bulk discount.", [PRICE], TAX, [PRICE], "+x\n" * 3000),
        AgentSnapshot("dev-2", "", [TAX], PRICE),
    ]
    prompt = render_case(case, agents, ["dev-4: Fix tax rounding (abc12345)"], "main")
    assert "case-3 needs a decision" in prompt
    assert f"- dev-2 cannot wait for `{PRICE}`: that would deadlock. Cycle." in prompt
    assert "- dev-3 asks for a decision: My task contradicts dev-1's." in prompt
    dev1 = f"### dev-1\nTask: Add a bulk discount.\nHolds: `{PRICE}`\nWaiting for: `{TAX}`"
    assert dev1 in prompt
    assert "Task: (not stated)" in prompt and "(diff truncated)" in prompt
    assert prompt.count("+x") <= MAX_DIFF_CHARS // 3 + 1
    assert "- dev-4: Fix tax rounding (abc12345)" in prompt
    assert "call resolve_case once" in prompt

    block = render_messages([Message("case-1", "Wait for dev-1."), Message("case-2", "Go.")])
    assert block.startswith("<gitforge-coordinator>") and block.endswith("</gitforge-coordinator>")
    assert "1. (case-1) Wait for dev-1.\n\n2. (case-2) Go." in block
