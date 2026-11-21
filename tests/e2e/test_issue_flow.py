"""Phase 7 end to end: a GitHub issue -> planner draft -> human approval -> parallel agents
-> QA verdicts -> evidence -> pull request. Scripted agents, fake model, fake ``gh``."""

import json
import textwrap
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.issues.models import Plan
from gitforge.issues.store import IssueStore
from gitforge.store.db import Database, default_db_path
from tests.conftest import git
from tests.e2e.forge_project import PR_URL, gh_calls, invoke, make_project, script_path

ISSUE = {
    "number": 12,
    "title": "Shipping costs and price formatting",
    "body": "Checkout needs a shipping fee and prices shown as dollars.",
    "url": "https://github.com/acme/shop/issues/12",
    "labels": [{"name": "enhancement"}],
    "state": "OPEN",
}

PLANNER = {
    "steps": [
        {"prompt": "Plan the issue.", "files": ["shop/pricing.py"]},
        {"call": {"tool": "submit_plan", "expect": "Plan saved", "arguments": {
            "criteria": ["calculate_shipping(kg) is 4.99 plus 1.25 per kg, in whole cents",
                         "format_price(amount) shows dollars with thousands separators"],
            "tasks": [
                {"title": "Add calculate_shipping", "intent": "pricing.py", "criteria": [1]},
                {"title": "Add format_price", "intent": "formatting.py", "criteria": [2]},
            ],
        }}},
    ]
}  # fmt: skip
DEV_1 = {"steps": [
    {"prompt": "Add calculate_shipping.", "files": ["shop/pricing.py"]},
    {"edit": {"file": "shop/pricing.py", "old": "return round_money(amount * TAX_RATES[region])\n",
              "new": "return round_money(amount * TAX_RATES[region])\n\n\n"
                     "def calculate_shipping(weight_kg: float) -> float:\n"
                     "    return round_money(4.99 + 1.25 * weight_kg)\n"}},
    {"submit": {"message": "Add calculate_shipping", "expect": "ACCEPTED"}},
]}  # fmt: skip
DEV_2 = {"steps": [
    {"write": {"file": "shop/formatting.py", "content": textwrap.dedent('''\
        from shop.pricing import round_money


        def format_price(amount: float) -> str:
            return f"${round_money(amount):,.2f}"
        ''')}},
    {"submit": {"message": "Add format_price", "expect": "ACCEPTED"}},
]}  # fmt: skip
QA = {"steps": [
    {"prompt": "Check the criteria.", "files": ["shop/pricing.py", "shop/formatting.py"]},
    {"call": {"tool": "report_criteria", "expect": "Recorded 2 verdicts. Every", "arguments": {
        "results": [
            {"criterion": "AC1", "verdict": "pass", "evidence": "shipping(2) == 7.49"},
            {"criterion": "AC2", "verdict": "pass", "evidence": "'$1,234.50'"},
        ]}}},
]}  # fmt: skip


@pytest.fixture
def project(git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    scripts = {"planner": PLANNER, "dev-1": DEV_1, "dev-2": DEV_2, "qa": QA}
    roles = {"planner": ["submit_plan"], "qa": ["report_criteria"]}
    return make_project(git_repo, tmp_path, monkeypatch, scripts, roles, ISSUE)


def test_issue_to_pull_request(project: Path, tmp_path: Path) -> None:
    repo = ["--repo", str(project)]
    store = IssueStore(project)

    assert "gh-12" in invoke("issue", "pull", "12", *repo)
    assert store.get("gh-12").labels == ("enhancement",)

    invoke("issue", "plan", "gh-12", *repo)
    plan = store.load_plan("gh-12")
    assert plan is not None and plan.status == "draft" and plan.drafted_by == "planner"
    assert [t.agent_id for t in plan.tasks] == ["dev-t1", "dev-t2"]

    # Nothing runs before approval.
    blocked = CliRunner().invoke(app, ["issue", "run", "gh-12", "--no-dashboard", *repo])
    assert blocked.exit_code == 1 and "draft" in blocked.output

    invoke("issue", "approve", "gh-12", *repo)
    # The human then points each task at its (scripted) agent: that edit withdraws approval.
    data = yaml.safe_load(store.plan_path("gh-12").read_text())
    for task, script in zip(data["tasks"], ("dev-1", "dev-2"), strict=True):
        task["agent"] = {"script": script_path(tmp_path, script)}
    store.plan_path("gh-12").write_text(yaml.safe_dump(data, sort_keys=False))
    assert not Plan.from_text(store.plan_path("gh-12").read_text()).approved
    changed = CliRunner().invoke(app, ["issue", "run", "gh-12", "--no-dashboard", *repo])
    assert changed.exit_code == 1 and "changed after approval" in changed.output
    invoke("issue", "approve", "gh-12", *repo)

    output = invoke("issue", "run", "gh-12", "--no-dashboard", *repo)
    assert "Ready for review" in output
    evidence = json.loads((store.dir("gh-12") / "evidence.json").read_text())
    assert evidence["ready"] and evidence["tests"]["passed"]
    assert {v["verdict"] for v in evidence["verdicts"].values()} == {"pass"}
    assert [t["accepted"] for t in evidence["tasks"]] == [1, 1]
    branch = "gitforge/issue/gh-12"
    assert "def calculate_shipping" in git(project, "show", f"{branch}:shop/pricing.py")
    assert "def format_price" in git(project, "show", f"{branch}:shop/formatting.py")
    assert "calculate_shipping" not in (project / "shop/pricing.py").read_text()  # main untouched

    db = Database(default_db_path(project))
    assert {r[0] for r in db.query("SELECT task_id FROM tasks")} == {"T1", "T2"}
    assert {tuple(r) for r in db.query("SELECT criterion_id, verdict FROM criteria_results")} == {
        ("AC1", "pass"), ("AC2", "pass"),
    }  # fmt: skip
    db.close()

    dry = invoke("issue", "pr", "gh-12", *repo)
    assert "Dry run" in dry and "gh pr create --repo acme/shop --base main" in dry
    body = (store.dir("gh-12") / "pr.md").read_text()
    assert "Closes #12." in body and "| AC1 |" in body

    assert PR_URL in invoke("issue", "pr", "gh-12", "--open", *repo)
    assert store.get("gh-12").pr_url == PR_URL
    assert git(tmp_path / "origin.git", "rev-parse", branch) == git(project, "rev-parse", branch)
    calls = gh_calls(tmp_path)
    assert calls[-1][:2] == ["pr", "create"] and "--head" in calls[-1]
    again = CliRunner().invoke(app, ["issue", "pr", "gh-12", "--open", *repo])
    assert again.exit_code == 1 and "already has a pull request" in again.output
