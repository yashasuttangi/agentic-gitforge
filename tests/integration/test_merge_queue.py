"""Merge queue and submissions with real git and the sample repo's real tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import MergeAccepted, MergeRejected, VerificationFinished
from gitforge.merge.engine import GitMergeEngine
from gitforge.merge.queue import MergeQueue, OutcomeStatus, RejectReason, Submission
from gitforge.merge.resolver import ResolutionRequest
from gitforge.merge.submit import SubmissionService
from gitforge.verify.tests import CommandVerifier
from gitforge.workspace.worktrees import WorktreeManager
from tests.conftest import TEST_COMMAND, commit_all, edit_file, git

PRICING = "shop/pricing.py"
GROSS = "    gross = unit_price * quantity\n"
BROKEN = "    gross = unit_price * quantity + 1  # off by one\n"


class FakeResolver:
    """Resolves by combining both sides' factors; records the request."""

    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.requests: list[ResolutionRequest] = []

    def resolve(self, request: ResolutionRequest) -> bool:
        self.requests.append(request)
        if self.succeed:
            path = request.workdir / PRICING
            text = path.read_text()
            start, end = text.index("<<<<<<<"), text.index(">>>>>>>")
            end = text.index("\n", end) + 1
            path.write_text(text[:start] + GROSS + text[end:])
        return True


class Setup:
    def __init__(self, repo: Path, resolver: FakeResolver | None = None) -> None:
        self.repo = repo
        self.bus = EventBus()
        self.events = EventCollector(self.bus)
        self.manager = WorktreeManager(repo, "t")
        workdir = self.manager.create_integration("main")
        self.queue = MergeQueue(
            repo, "main", GitMergeEngine(repo, workdir), CommandVerifier(TEST_COMMAND), self.bus,
            resolver=resolver, intents={"a": "add a surcharge", "b": "double prices"},
        )  # fmt: skip
        self.submissions = SubmissionService(self.queue, {}, "main")
        self.queue.start()

    def agent(self, agent_id: str) -> Path:
        worktree = self.manager.create(agent_id, "main")
        self.submissions.add_agent(agent_id, worktree)
        return worktree.path


@pytest.fixture
def setup(git_repo: Path) -> Iterator[Setup]:
    s = Setup(git_repo)
    yield s
    s.queue.stop()


def main_head(repo: Path) -> str:
    return git(repo, "rev-parse", "main")


def test_accepted_submission_lands_on_main(setup: Setup) -> None:
    tree = setup.agent("a")
    edit_file(tree / PRICING, '"""Price, discount, and tax calculations."""', '"""Prices."""')
    before = main_head(setup.repo)

    outcome = setup.submissions.submit("a", "Shorter docstring")
    assert outcome.status is OutcomeStatus.ACCEPTED
    assert main_head(setup.repo) == outcome.commit != before
    assert '"""Prices."""' in (setup.repo / PRICING).read_text()  # user's checkout fast-forwarded
    assert git(tree, "log", "-1", "--format=%an <%ae>") == "a <a@gitforge.invalid>"
    assert len(setup.events.of(MergeAccepted)) == 1
    assert setup.events.of(VerificationFinished)[0].passed

    again = setup.submissions.submit("a", "no changes")
    assert again.status is OutcomeStatus.NOTHING


def test_broken_merge_is_rejected_with_test_output(setup: Setup) -> None:
    tree = setup.agent("a")
    edit_file(tree / PRICING, GROSS, BROKEN)
    before = main_head(setup.repo)

    outcome = setup.submissions.submit("a", "Off by one")
    assert (outcome.status, outcome.reason) == (OutcomeStatus.REJECTED, RejectReason.TESTS)
    assert main_head(setup.repo) == before  # nothing landed
    text = setup.submissions.describe("a", outcome)
    assert text.startswith("REJECTED: tests failed")
    assert "test_calculate_price_with_discount" in text and "failed" in text

    edit_file(tree / PRICING, BROKEN, GROSS)  # the agent fixes it and resubmits
    assert setup.submissions.submit("a", "Fix").status is OutcomeStatus.ACCEPTED
    assert [e.reason for e in setup.events.of(MergeRejected)] == ["tests failed"]


def test_conflict_without_resolver_is_sent_back_to_the_agent(setup: Setup) -> None:
    tree_a, tree_b = setup.agent("a"), setup.agent("b")
    edit_file(tree_a / PRICING, GROSS, "    gross = unit_price * quantity * 1\n")
    edit_file(tree_b / PRICING, GROSS, "    gross = unit_price * quantity * 1.0\n")
    assert setup.submissions.submit("a", "A").status is OutcomeStatus.ACCEPTED

    outcome = setup.submissions.submit("b", "B")
    assert (outcome.status, outcome.reason) == (OutcomeStatus.REJECTED, RejectReason.CONFLICT)
    text = setup.submissions.describe("b", outcome)
    assert "`shop/pricing.py::calculate_price` was changed on both sides" in text
    assert "has been merged into your workspace" in text
    assert "<<<<<<<" in (tree_b / PRICING).read_text()  # markers for the agent to resolve

    (tree_b / PRICING).write_text((setup.repo / PRICING).read_text())  # agent resolves
    assert setup.submissions.submit("b", "Resolved").status is OutcomeStatus.ACCEPTED


def test_unsubmitted_work_detection(setup: Setup) -> None:
    tree = setup.agent("a")
    assert not setup.submissions.has_unsubmitted_work("a")
    (tree / "shop/__pycache__").mkdir(exist_ok=True)
    (tree / "shop/__pycache__/x.pyc").write_bytes(b"cache")
    assert not setup.submissions.has_unsubmitted_work("a")  # caches never count
    edit_file(tree / PRICING, '"""Price', '"""The price')
    assert setup.submissions.has_unsubmitted_work("a")
    setup.submissions.submit("a", "docs")
    assert not setup.submissions.has_unsubmitted_work("a")
    assert "__pycache__" not in git(setup.repo, "ls-tree", "-r", "--name-only", "main")


def test_resolver_fixes_same_entity_conflict(git_repo: Path) -> None:
    resolver = FakeResolver()
    s = Setup(git_repo, resolver)
    try:
        tree_a, tree_b = s.agent("a"), s.agent("b")
        edit_file(tree_a / PRICING, GROSS, "    gross = unit_price * quantity * 1\n")
        edit_file(tree_b / PRICING, GROSS, "    gross = unit_price * quantity * 1.0\n")
        assert s.submissions.submit("a", "A").status is OutcomeStatus.ACCEPTED
        outcome = s.submissions.submit("b", "B")
    finally:
        s.queue.stop()

    assert outcome.status is OutcomeStatus.ACCEPTED
    [request] = resolver.requests
    assert request.incoming.agent_id == "b" and request.incoming.task == "double prices"
    assert [(i.agent_id, i.task) for i in request.existing] == [("a", "add a surcharge")]
    assert request.conflicts[0].entities[0].entity_id == "shop/pricing.py::calculate_price"


def test_failed_resolution_is_rejected(git_repo: Path) -> None:
    s = Setup(git_repo, FakeResolver(succeed=False))
    try:
        tree_a, tree_b = s.agent("a"), s.agent("b")
        edit_file(tree_a / PRICING, GROSS, "    gross = unit_price * quantity * 1\n")
        edit_file(tree_b / PRICING, GROSS, "    gross = unit_price * quantity * 1.0\n")
        s.submissions.submit("a", "A")
        outcome = s.submissions.submit("b", "B")
    finally:
        s.queue.stop()
    assert outcome.reason == RejectReason.CONFLICT
    assert "resolver agent could not resolve it" in outcome.details


def test_queue_processes_in_order(setup: Setup) -> None:
    trees = [setup.agent(a) for a in ("a", "b")]
    edit_file(trees[0] / "shop/cart.py", '"""Shopping cart."""', '"""Cart."""')
    edit_file(
        trees[1] / "shop/orders.py", '"""Order placement and cancellation."""', '"""Orders."""'
    )
    futures = []
    for agent_id, tree in zip(("a", "b"), trees, strict=True):
        head = commit_all(tree, agent_id)
        branch = setup.submissions.worktrees[agent_id].branch
        futures.append(setup.queue.submit(Submission(agent_id, branch, head, agent_id)))
    outcomes = [f.result(timeout=60) for f in futures]
    assert [o.status for o in outcomes] == [OutcomeStatus.ACCEPTED, OutcomeStatus.ACCEPTED]
    assert [e.agent_id for e in setup.events.of(MergeAccepted)] == ["a", "b"]


def test_gate_off_lands_a_broken_merge_and_records_it(git_repo: Path) -> None:
    """``layers.gate: false``: tests run and are recorded, but do not decide."""
    setup = Setup(git_repo)
    setup.queue.gate = False
    try:
        tree = setup.agent("a")
        edit_file(tree / PRICING, GROSS, BROKEN)
        outcome = setup.submissions.submit("a", "Off by one")
    finally:
        setup.queue.stop()
    assert outcome.status is OutcomeStatus.ACCEPTED and not outcome.tests_gated
    assert outcome.commit is not None
    assert setup.submissions.describe("a", outcome).endswith(f"as {outcome.commit[:10]}.")
    assert "off by one" in (git_repo / PRICING).read_text()
    [accepted] = setup.events.of(MergeAccepted)
    assert not accepted.tests_passed
    assert not setup.events.of(VerificationFinished)[0].passed
