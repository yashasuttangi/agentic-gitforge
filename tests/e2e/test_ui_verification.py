"""Phase 8 end to end: the QA agent compares before/after screenshots of the app, and the
pull request embeds them from the evidence branch. Scripted agents, fake model, fake gh."""

import json
import sys
from pathlib import Path

import pytest
import yaml

from gitforge.issues.models import Criterion, Plan, PlannedTask
from gitforge.issues.pr import EVIDENCE_BRANCH
from gitforge.issues.store import IssueStore
from tests.conftest import git, requires_browser
from tests.e2e.forge_project import PR_URL, invoke, make_project, script_path

pytest.importorskip("skimage")
pytestmark = requires_browser

PAGE = "<html><body><h1>Cart</h1><p>Total: $10.00</p></body></html>\n"
DEV = {"steps": [
    {"edit": {"file": "site/index.html", "old": "Total: $10.00",
              "new": "Total: $10.00 <b>+ $4.99 shipping</b>"}},
    {"submit": {"message": "Show shipping", "expect": "ACCEPTED"}},
]}  # fmt: skip
VERDICT = {
    "call": {
        "tool": "report_criteria",
        "arguments": {
            "results": [
                {
                    "criterion": "AC1",
                    "verdict": "pass",
                    "evidence": "after screenshot shows + $4.99",
                }
            ]
        },
    }
}
QA_LOOKS = {"steps": [
    {"call": {"tool": "capture_screenshots", "expect": "Captured 1 page(s)", "arguments": {}}},
    VERDICT,
]}  # fmt: skip
QA_SKIPS = {"steps": [VERDICT]}


def setup(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qa: dict) -> IssueStore:  # type: ignore[type-arg]
    (repo / "site").mkdir()
    (repo / "site/index.html").write_text(PAGE)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "Add the cart page")
    ui = {"start": [sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1",
                    "--directory", "site"],
          "pages": ["/"], "viewport": {"width": 480, "height": 240}}  # fmt: skip
    roles = {"qa": ["report_criteria", "capture_screenshots"]}
    scripts = {"dev": DEV, "qa": qa}
    make_project(repo, tmp_path, monkeypatch, scripts, roles, issue={}, settings={"ui": ui})
    store = IssueStore(repo)
    issue = store.new_local("Show shipping on the cart page")
    task = PlannedTask("T1", "Show shipping", "Add the fee to the total line", criteria=("AC1",),
                       agent={"script": script_path(tmp_path, "dev")})  # fmt: skip
    store.save_plan(Plan(issue.id, (Criterion("AC1", "The cart shows the shipping fee"),), (task,)))
    invoke("issue", "approve", issue.id, "--repo", str(repo))
    return store


def test_qa_compares_screenshots_and_the_pr_embeds_them(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = setup(git_repo, tmp_path, monkeypatch, QA_LOOKS)
    repo = ["--repo", str(git_repo)]
    output = invoke("issue", "run", "local-1", "--no-dashboard", *repo)
    assert "Ready for review" in output

    evidence = json.loads((store.dir("local-1") / "evidence.json").read_text())
    [shot] = evidence["screenshots"]
    assert shot["page"] == "/" and shot["reviewed"] and 0 < shot["changed"] < 0.5
    assert shot["ssim"] < 1.0 and not evidence["ui_error"]
    shots = store.dir("local-1") / "screenshots"
    assert {p.name for p in shots.glob("*.png")} == {
        "index-before.png", "index-after.png", "index-diff.png",
    }  # fmt: skip
    copies = list((git_repo / ".gitforge/worktrees").glob("*/qa/gitforge-screenshots/*.png"))
    assert len(copies) == 3  # the QA agent got the images in its own workspace
    report = (store.dir("local-1") / "evidence.md").read_text()
    assert "### Screenshots" in report and "](screenshots/index-diff.png)" in report

    assert PR_URL in invoke("issue", "pr", "local-1", "--open", *repo)
    origin = tmp_path / "origin.git"
    commit = git(origin, "rev-parse", EVIDENCE_BRANCH)
    files = git(origin, "ls-tree", "-r", "--name-only", EVIDENCE_BRANCH).splitlines()
    assert sorted(files) == [f"local-1/index-{s}.png" for s in ("after", "before", "diff")]
    body = (store.dir("local-1") / "pr.md").read_text()
    url = f"https://github.com/acme/shop/blob/{commit}/local-1/index-diff.png?raw=true"
    assert url in body and "](screenshots/" not in body
    assert (
        git(git_repo, "ls-tree", "-r", "--name-only", "gitforge/issue/local-1").count(".png") == 0
    )


def test_default_pages_are_captured_even_if_qa_does_not_look(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = setup(git_repo, tmp_path, monkeypatch, QA_SKIPS)
    invoke("issue", "run", "local-1", "--no-dashboard", "--repo", str(git_repo))
    evidence = json.loads((store.dir("local-1") / "evidence.json").read_text())
    assert [(s["page"], s["reviewed"]) for s in evidence["screenshots"]] == [("/", False)]
    assert "not reviewed by QA" in (store.dir("local-1") / "evidence.md").read_text()
    assert yaml.safe_load((git_repo / ".gitforge/project.yaml").read_text())["ui"]["pages"] == ["/"]
