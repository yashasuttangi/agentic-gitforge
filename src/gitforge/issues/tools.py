"""MCP tools for issue work: ``submit_plan`` (planner) and ``report_criteria`` (QA)."""

from collections.abc import Callable, Collection
from typing import Any

from gitforge.issues.models import Criterion, Issue, Plan, PlanError, PlannedTask
from gitforge.mcp.server import Tool, ToolError
from gitforge.mcp.tools import CRITERIA_TOOL, PLAN_TOOL

VERDICTS = ("pass", "fail")

PlanSink = Callable[[Plan, str], None]  # (draft plan, planner agent id)
VerdictSink = Callable[[str, str, str, str], None]  # (agent id, criterion id, verdict, evidence)


def submit_plan_tool(issue: Issue, roles: Collection[str], save: PlanSink) -> Tool:
    def handle(agent_id: str, args: dict[str, Any]) -> str:
        criteria = tuple(
            Criterion(f"AC{n}", str(text).strip())
            for n, text in enumerate(args["criteria"], start=1)
        )
        tasks = tuple(
            PlannedTask(
                id=f"T{n}",
                title=str(task["title"]).strip(),
                intent=str(task.get("intent", "")).strip(),
                role=str(task.get("role") or "dev"),
                criteria=tuple(_criterion_id(c) for c in task.get("criteria") or ()),
            )
            for n, task in enumerate(args["tasks"], start=1)
        )
        plan = Plan(issue.id, criteria, tasks, drafted_by=agent_id)
        try:
            plan.validate(set(roles))
        except PlanError as exc:
            raise ToolError(f"Plan not saved: {exc}. Fix it and call {PLAN_TOOL} again.") from exc
        save(plan, agent_id)
        return (
            f"Plan saved as a draft: {len(criteria)} acceptance criteria, {len(tasks)} tasks. "
            "A human reviews and approves it before any work starts. You are done."
        )

    return Tool(
        PLAN_TOOL,
        f"Submit acceptance criteria and a task split for issue {issue.id}. Criteria must be "
        "checkable by reading code or running tests. Each task names the criteria it serves "
        "by number (1 = the first criterion).",
        {
            "type": "object",
            "properties": {
                "criteria": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "intent": {"type": "string", "description": "What to change, why."},
                            "role": {"type": "string", "description": "Default: dev."},
                            "criteria": {"type": "array", "items": {"type": "integer"}},
                        },
                        "required": ["title", "intent"],
                    },
                },
            },
            "required": ["criteria", "tasks"],
        },
        handle,
    )


def report_criteria_tool(plan: Plan, record: VerdictSink) -> Tool:
    def handle(agent_id: str, args: dict[str, Any]) -> str:
        results = list(args["results"])
        for result in results:
            criterion_id = _criterion_id(result["criterion"])
            verdict = str(result["verdict"]).lower()
            if plan.criterion(criterion_id) is None:
                raise ToolError(f"unknown criterion {criterion_id!r}; use {_ids(plan)}")
            if verdict not in VERDICTS:
                raise ToolError(f"verdict must be pass or fail, not {verdict!r}")
            evidence = str(result.get("evidence", "")).strip()
            if not evidence:
                raise ToolError(f"{criterion_id}: say what you ran or read (evidence)")
        for result in results:
            record(agent_id, _criterion_id(result["criterion"]), str(result["verdict"]).lower(),
                   str(result.get("evidence", "")).strip())  # fmt: skip
        reported = {_criterion_id(r["criterion"]) for r in results}
        missing = [c.id for c in plan.criteria if c.id not in reported]
        if missing:
            return f"Recorded {len(results)} verdicts. Still missing: {', '.join(missing)}."
        return f"Recorded {len(results)} verdicts. Every criterion has a verdict; you are done."

    return Tool(
        CRITERIA_TOOL,
        "Report a verdict (pass or fail) and evidence for acceptance criteria of the issue. "
        f"Criteria: {_ids(plan)}. Call it again to add or replace verdicts.",
        {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "criterion": {"type": "string", "description": "e.g. AC1"},
                            "verdict": {"type": "string", "enum": list(VERDICTS)},
                            "evidence": {"type": "string"},
                        },
                        "required": ["criterion", "verdict", "evidence"],
                    },
                }
            },
            "required": ["results"],
        },
        handle,
    )


def _criterion_id(value: Any) -> str:
    """``1`` or ``"1"`` or ``"ac1"`` -> ``"AC1"``."""
    text = str(value).strip().upper()
    return text if text.startswith("AC") else f"AC{text}"


def _ids(plan: Plan) -> str:
    return ", ".join(c.id for c in plan.criteria)
