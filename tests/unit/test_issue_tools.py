"""The planner's submit_plan and QA's report_criteria tools."""

import pytest

from gitforge.issues.models import Criterion, Issue, Plan, PlannedTask
from gitforge.issues.tools import report_criteria_tool, submit_plan_tool
from gitforge.mcp.server import ToolError

ISSUE = Issue("local-1", "Add shipping")
ROLES = {"dev", "qa", "planner", "resolver"}


def test_submit_plan_numbers_criteria_and_tasks() -> None:
    saved: list[tuple[Plan, str]] = []
    tool = submit_plan_tool(ISSUE, ROLES, lambda plan, agent: saved.append((plan, agent)))
    text = tool.handler("planner", {
        "criteria": ["ships", "formats"],
        "tasks": [{"title": "A", "intent": "a", "criteria": [1]},
                  {"title": "B", "intent": "b", "criteria": ["AC2", "ac1"]}],
    })  # fmt: skip
    assert text.startswith("Plan saved as a draft: 2 acceptance criteria, 2 tasks")
    [(plan, agent)] = saved
    assert agent == "planner" and plan.status == "draft" and plan.drafted_by == "planner"
    assert [c.id for c in plan.criteria] == ["AC1", "AC2"]
    assert [(t.id, t.role, t.criteria) for t in plan.tasks] == [
        ("T1", "dev", ("AC1",)), ("T2", "dev", ("AC2", "AC1")),
    ]  # fmt: skip


def test_submit_plan_rejects_invalid_plans() -> None:
    tool = submit_plan_tool(ISSUE, ROLES, lambda plan, agent: None)
    with pytest.raises(ToolError, match="unknown criteria"):
        tool.handler("planner", {"criteria": ["x"], "tasks": [{"title": "A", "intent": "a",
                                                                "criteria": [3]}]})  # fmt: skip
    with pytest.raises(ToolError, match="at least one task"):
        tool.handler("planner", {"criteria": ["x"], "tasks": []})


def test_report_criteria() -> None:
    plan = Plan("local-1", (Criterion("AC1", "a"), Criterion("AC2", "b")),
                (PlannedTask("T1", "t", "i"),))  # fmt: skip
    recorded: list[tuple[str, str, str, str]] = []
    tool = report_criteria_tool(plan, lambda *row: recorded.append(row))
    first = tool.handler("qa", {"results": [{"criterion": "ac1", "verdict": "PASS",
                                             "evidence": "ran tests"}]})  # fmt: skip
    assert first == "Recorded 1 verdicts. Still missing: AC2."
    assert recorded == [("qa", "AC1", "pass", "ran tests")]
    with pytest.raises(ToolError, match="unknown criterion"):
        tool.handler("qa", {"results": [{"criterion": "AC7", "verdict": "pass", "evidence": "x"}]})
    with pytest.raises(ToolError, match="pass or fail"):
        tool.handler("qa", {"results": [{"criterion": "AC2", "verdict": "maybe", "evidence": "x"}]})
    with pytest.raises(ToolError, match="evidence"):
        tool.handler("qa", {"results": [{"criterion": "AC2", "verdict": "fail", "evidence": " "}]})
    assert len(recorded) == 1  # nothing recorded from a rejected call
