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
        cache_write_tokens=20,
        cache_read_tokens=30,
        cost_usd=0.0125,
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
    assert e.ready and e.coordination["claims"] == 1 and e.tokens == 155
    assert "Model calls: 1 (155 tokens, $0.0125)." in to_markdown(e)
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


def test_screenshots_section_and_pr_image_urls() -> None:
    from gitforge.verify.screenshots import Screenshot

    shot = Screenshot("/cart", "cart-before.png", "cart-after.png", "cart-diff.png", 0.97, 0.031,
                      False, True)  # fmt: skip
    verdicts = {"AC1": Verdict("pass", "x", "qa"), "AC2": Verdict("pass", "y", "qa")}
    e = collect(
        ISSUE, PLAN, DEV, [], verdicts,
        branch="b", target_branch="main", base_commit="a" * 40, head_commit="c" * 40,
        tests=PASSED, test_command=["pytest"], runs=["r"], screenshots=[shot],
    )  # fmt: skip
    local = to_markdown(e)
    assert "### Screenshots" in local and "SSIM 0.970<br>3.1% changed<br>reviewed by QA" in local
    assert "![/cart diff](screenshots/cart-diff.png)" in local
    remote = to_markdown(e, image_url=lambda name: f"https://img/{name}")
    assert "![/cart before](https://img/cart-before.png)" in remote

    failed = collect(
        ISSUE, PLAN, DEV, [], {"AC1": Verdict("pass", "x"), "AC2": Verdict("pass", "y")},
        branch="b", target_branch="main", base_commit="a" * 40, head_commit="c" * 40,
        tests=PASSED, test_command=["pytest"], runs=["r"], ui_error="the app exited with code 1",
    )  # fmt: skip
    assert failed.problems == ["screenshots failed"]
    assert "Screenshots failed: the app exited with code 1" in to_markdown(failed)
