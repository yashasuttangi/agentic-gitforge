"""Issue and plan files, approval and validation."""

import pytest

from gitforge.issues.models import Criterion, Issue, Plan, PlanError, PlannedTask

ROLES = {"dev", "qa", "planner", "resolver"}


def plan(**changes: object) -> Plan:
    base = Plan(
        "gh-3",
        (Criterion("AC1", "it works"), Criterion("AC2", "it is fast")),
        (PlannedTask("T1", "Build", "Write it", criteria=("AC1",)),
         PlannedTask("T2", "Tune", "Speed it up", criteria=("AC2",))),
    )  # fmt: skip
    return Plan(**{**base.__dict__, **changes})


def test_issue_round_trip() -> None:
    issue = Issue("gh-3", "Fix: it", "Body with --- inside", "github", 3, "https://x/3", ("bug",))
    assert Issue.from_text(issue.to_text()) == issue
    assert issue.branch == "gitforge/issue/gh-3"


def test_plan_round_trip_and_approval() -> None:
    draft = plan()
    assert Plan.from_text(draft.to_text()) == draft
    approved = draft.approve("Ana", "2026-11-10T09:00:00+00:00")
    assert approved.approved and Plan.from_text(approved.to_text()).approved
    edited = Plan.from_text(approved.to_text().replace("it is fast", "it is very fast"))
    assert edited.status == "approved" and not edited.approved  # editing withdraws approval
    assert "- AC2: it is fast" in draft.criteria_text()
    assert draft.criteria_text(("AC1",)) == "- AC1: it works"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"criteria": ()}, "at least one acceptance criterion"),
        ({"tasks": ()}, "at least one task"),
        ({"tasks": (PlannedTask("T1", "a", "b", role="ops"),)}, "unknown role"),
        ({"tasks": (PlannedTask("T1", "a", "b", role="qa"),)}, "cannot take a task"),
        ({"tasks": (PlannedTask("T1", "a", "b", criteria=("AC9",)),)}, "unknown criteria"),
        ({"tasks": (PlannedTask("T1", "a", "b"), PlannedTask("T1", "c", "d"))}, "duplicate task"),
        ({"tasks": (PlannedTask("T1", "a", "b", agent={"env": {}}),)}, "agent may only set"),
    ],
)
def test_invalid_plans(changes: dict[str, object], message: str) -> None:
    with pytest.raises(PlanError, match=message):
        plan(**changes).validate(ROLES)
