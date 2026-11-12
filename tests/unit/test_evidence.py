"""The evidence report: problems found, and what the PR body says."""

from gitforge.events.models import (
    AgentExited,
    ClaimAcquired,
    Event,
    MergeAccepted,
    MergeRejected,
    ModelCallLogged,
)
from gitforge.issues.evidence import Verdict, collect, to_markdown
from gitforge.issues.models import Criterion, Issue, Plan, PlannedTask
from gitforge.verify.tests import VerificationResult

ISSUE = Issue("gh-4", "Add shipping", source="github", number=4, url="https://x/issues/4")
PLAN = Plan(
    "gh-4", (Criterion("AC1", "ships | fast"), Criterion("AC2", "formats")),
    (PlannedTask("T1", "Ship", "i", criteria=("AC1",)), PlannedTask("T2", "Fmt", "i")),
).approve("Ana", "2026-11-12T10:00:00+00:00")  # fmt: skip
PASSED = VerificationResult(True, 0, "2 passed", 1200)
DEV: list[Event] = [
    ClaimAcquired(agent_id="dev-t1", entity_id="e"),
    MergeRejected(submission_id="s1", agent_id="dev-t1", reason="tests failed", details=""),
    MergeAccepted(submission_id="s2", agent_id="dev-t1", commit="c", target_branch="b"),
    MergeAccepted(submission_id="s3", agent_id="dev-t2", commit="d", target_branch="b"),
    AgentExited(agent_id="dev-t1", returncode=0),
    AgentExited(agent_id="dev-t2", returncode=0),
    ModelCallLogged(
        agent_id="dev-t1",
        call_id="1",
        log_path="",
        status_code=200,
        input_tokens=100,
        output_tokens=5,
    ),
]


def evidence(verdicts: dict[str, Verdict], tests: VerificationResult = PASSED):  # type: ignore[no-untyped-def]
    return collect(
        ISSUE, PLAN, DEV, [], verdicts, branch="gitforge/issue/gh-4", target_branch="main",
        base_commit="a" * 40, head_commit="b" * 40, tests=tests,
        test_command=["pytest"], runs=["r1", "r1-qa"],
    )  # fmt: skip


def test_ready_report() -> None:
    e = evidence({"AC1": Verdict("pass", "ran it", "qa"), "AC2": Verdict("pass", "read it", "qa")})
    assert e.ready and e.coordination["claims"] == 1 and e.tokens == 105
    assert [(t.accepted, t.rejected) for t in e.tasks] == [(1, ["tests failed"]), (1, [])]
    text = to_markdown(e)
    assert "✅ Ready for review" in text and "[gh-4](https://x/issues/4)" in text
    assert "| AC1 | ships \\| fast | ✅ pass | ran it |" in text
    assert "approved by Ana" in text and text.rstrip().endswith("Closes #4.")


def test_problems_are_listed() -> None:
    failing = VerificationResult(False, 1, "1 failed", 900)
    e = evidence({"AC1": Verdict("fail", "broke", "qa")}, tests=failing)
    assert e.problems == ["AC1 is fail", "AC2 is not verified", "tests fail on gitforge/issue/gh-4"]
    assert "⚠️ Needs attention" in to_markdown(e)
