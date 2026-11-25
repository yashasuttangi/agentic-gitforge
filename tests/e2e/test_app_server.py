"""Phase 9: the app server drives the whole issue flow over its API (what the desktop app
shows). Scripted agents, fake model, fake gh."""

import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from gitforge.app.server import TOKEN_HEADER, create_app_server
from gitforge.projects.registry import ProjectRegistry
from tests.e2e.forge_project import PR_URL, make_project, script_path
from tests.e2e.test_issue_flow import DEV_1, DEV_2, ISSUE, PLANNER, QA

TOKEN = "test-token"


@pytest.fixture
def client(git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    scripts = {"planner": PLANNER, "dev-1": DEV_1, "dev-2": DEV_2, "qa": QA}
    roles = {"planner": ["submit_plan"], "qa": ["report_criteria"]}
    make_project(git_repo, tmp_path, monkeypatch, scripts, roles, ISSUE)
    registry = ProjectRegistry(tmp_path / "home")
    registry.add(str(git_repo), name="shop")
    app = create_app_server(registry, token=TOKEN)
    return TestClient(app, headers={TOKEN_HEADER: TOKEN})


def wait(client: TestClient, job: dict[str, Any], timeout_s: float = 90) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        current: dict[str, Any] = client.get(f"/api/jobs/{job['id']}").json()
        if current["status"] != "running":
            assert current["status"] == "done", current
            return current
        time.sleep(0.2)
    raise AssertionError(f"job {job['id']} did not finish")


def test_issue_flow_over_the_api(client: TestClient, tmp_path: Path) -> None:
    issues = "/api/projects/shop/issues"
    assert [p["name"] for p in client.get("/api/projects").json()] == ["shop"]
    created = client.post(issues, json={"title": "Shipping and formatting", "body": "Both."})
    assert created.status_code == 201 and created.json()["id"] == "local-1"
    base = f"{issues}/local-1"

    plan_job = client.post(f"{base}/plan", json={})
    assert plan_job.status_code == 202
    assert client.post(f"{base}/run").status_code == 409  # one job per project at a time
    assert wait(client, plan_job.json())["result"] == {"criteria": 2, "tasks": 2}
    view = client.get(base).json()
    assert view["plan"]["status"] == "draft" and not view["plan"]["approved"]

    # The human points the tasks at their (scripted) agents in the plan editor.
    data = yaml.safe_load(view["plan"]["text"])
    data["issue"] = "local-1"
    for task, script in zip(data["tasks"], ("dev-1", "dev-2"), strict=True):
        task["agent"] = {"script": script_path(tmp_path, script)}
    assert client.put(f"{base}/plan", json={"text": "tasks: oops"}).status_code == 400
    assert client.put(f"{base}/plan", json={"text": yaml.safe_dump(data)}).status_code == 200
    approved = client.post(f"{base}/approve")
    assert approved.status_code == 200, approved.text

    result = wait(client, client.post(f"{base}/run").json())
    assert result["result"] == {"ready": True, "problems": []} and len(result["runs"]) == 2
    view = client.get(base).json()
    assert "Ready for review" in view["evidence"]["markdown"] and view["evidence"]["ready"]
    assert "gh pr create --repo" not in str(view["pr_preview"])  # commands are argv lists
    assert view["pr_preview"]["head"] == "gitforge/issue/local-1"

    runs = client.get("/projects/shop/dashboard/api/runs").json()
    assert {r["id"] for r in runs} >= set(result["runs"])
    assert client.get("/projects/shop/dashboard/").status_code == 200

    assert client.post(f"{base}/pr", json={}).status_code == 400  # must be confirmed
    opened = wait(client, client.post(f"{base}/pr", json={"confirm": True}).json())
    assert opened["result"] == {"url": PR_URL}
    assert client.get(issues).json()[0]["pr"] == PR_URL


def test_token_files_and_errors(client: TestClient) -> None:
    bare = TestClient(client.app)
    assert bare.get("/api/projects").status_code == 403
    assert bare.get("/api/projects", headers={TOKEN_HEADER: "wrong"}).status_code == 403
    assert bare.get(f"/api/projects?token={TOKEN}").status_code == 200  # images use ?token=
    assert (
        bare.post(f"/api/projects/shop/issues?token={TOKEN}", json={"title": "x"}).status_code
        == 403
    )
    assert bare.get("/").status_code == 200  # the page itself is public; its data is not

    client.post("/api/projects/shop/issues", json={"title": "x"})
    files = "/api/projects/shop/issues/local-1/files"
    assert client.get(f"{files}/issue.md").status_code == 200
    assert client.get(f"{files}/../../project.yaml").status_code == 404
    assert client.get("/api/projects/nope/issues").status_code == 404
    assert client.get("/api/projects/shop/issues/local-9").status_code == 404
    assert client.post("/api/projects/shop/issues", json={"title": " "}).status_code == 400
    assert client.get("/api/jobs/999").status_code == 404
