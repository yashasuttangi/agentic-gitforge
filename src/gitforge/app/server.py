"""The app server: a JSON API over projects and issues, per-project dashboards, and the UI.

    GET  /                                        the app UI (``static/``, built from ui/app)
    GET  /api/projects                            registered projects
    POST /api/projects                            {source, name?}  register or clone (a job)
    GET  /api/projects/<p>/issues                 issues with plan / evidence / PR state
    POST /api/projects/<p>/issues                 {title, body}  a local issue
    POST /api/projects/<p>/issues/pull            {numbers?}  fetch GitHub issues (a job)
    GET  /api/projects/<p>/issues/<id>            issue, plan (YAML text), evidence, PR preview
    PUT  /api/projects/<p>/issues/<id>/plan       {text}  edit the plan (withdraws approval)
    POST /api/projects/<p>/issues/<id>/plan       run the planner (a job)
    POST /api/projects/<p>/issues/<id>/approve
    POST /api/projects/<p>/issues/<id>/run        dev agents, QA, tests, evidence (a job)
    POST /api/projects/<p>/issues/<id>/pr         {confirm: true}  push and open the PR (a job)
    GET  /api/projects/<p>/issues/<id>/files/...  screenshots and other evidence files
    GET  /api/jobs/<id>                           a job's status and result
    GET  /projects/<p>/dashboard/                 the live dashboard for that project

Every ``/api`` request must carry the per-launch token (``X-GitForge-Token``; GET requests
may pass it as ``?token=``, for images), so other web pages open in a browser cannot drive
the API. Dashboards are read-only and need none.
"""

import contextlib
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from gitforge.agents.roles import load_roles
from gitforge.app.jobs import JobConflict, JobRunner
from gitforge.config import ConfigError
from gitforge.dashboard.server import LATEST, recorded_runs, stream_events
from gitforge.dashboard.server import STATIC_DIR as DASHBOARD_STATIC
from gitforge.issues.github import GitHub, GitHubError
from gitforge.issues.models import Plan
from gitforge.issues.planning import plan_issue
from gitforge.issues.pr import open_pr, prepare_pr
from gitforge.issues.runs import run_issue
from gitforge.issues.store import IssueStore
from gitforge.projects.registry import Project, ProjectError, ProjectRegistry, load_settings
from gitforge.serving import revalidate_ui, versioned_page
from gitforge.store.db import default_db_path

STATIC_DIR = Path(__file__).parent / "static"
TOKEN_HEADER = "X-GitForge-Token"


def create_app_server(registry: ProjectRegistry | None = None, token: str | None = None) -> FastAPI:
    registry = registry or ProjectRegistry()
    jobs = JobRunner()

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        jobs.shutdown()  # closing the app stops runs in progress (their agents too)

    app = FastAPI(title="GitForge", lifespan=lifespan)
    app.state.token = token or secrets.token_urlsafe(24)
    app.state.jobs = jobs
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    revalidate_ui(app)

    @app.middleware("http")
    async def require_token(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        given = request.headers.get(TOKEN_HEADER, "")
        if not given and request.method == "GET":  # <img> cannot send headers
            given = request.query_params.get("token", "")
        if request.url.path.startswith("/api/") and not secrets.compare_digest(
            given, app.state.token
        ):
            return JSONResponse({"detail": "missing or wrong token"}, status_code=403)
        return await call_next(request)

    def project(name: str) -> Project:
        try:
            return registry.get(name)
        except ProjectError as exc:
            raise HTTPException(404, str(exc)) from exc

    def issue_store(name: str) -> IssueStore:
        return IssueStore(project(name).path)

    def start(name: str, title: str, work: Callable[..., Any]) -> JSONResponse:
        try:
            job = jobs.start(name, title, work)
        except JobConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse(job.to_json(), status_code=202)

    # --- UI and dashboards ------------------------------------------------------

    @app.get("/")
    async def index() -> HTMLResponse:
        return versioned_page(STATIC_DIR / "index.html")

    @app.get("/projects/{name}/dashboard/")
    async def dashboard(name: str) -> HTMLResponse:
        project(name)
        return versioned_page(DASHBOARD_STATIC / "index.html")

    @app.get("/projects/{name}/dashboard/static/{file}")
    async def dashboard_static(name: str, file: str) -> FileResponse:
        path = (DASHBOARD_STATIC / file).resolve()
        if path.parent != DASHBOARD_STATIC.resolve() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path)

    @app.get("/projects/{name}/dashboard/api/runs")
    async def dashboard_runs(name: str) -> JSONResponse:
        return JSONResponse(recorded_runs(default_db_path(project(name).path)))

    @app.websocket("/projects/{name}/dashboard/ws")
    async def dashboard_stream(
        websocket: WebSocket, name: str, run: str = LATEST, after: int = 0
    ) -> None:
        await stream_events(websocket, default_db_path(project(name).path), run, after)

    # --- projects -----------------------------------------------------------------

    @app.get("/api/projects")
    async def list_projects() -> JSONResponse:
        return JSONResponse([_project_json(p, jobs) for p in registry.list()])

    @app.post("/api/projects")
    async def add_project(body: dict[str, Any]) -> JSONResponse:
        source = str(body.get("source", "")).strip()
        if not source:
            raise HTTPException(400, "source is required (a repo URL or a local path)")
        name = body.get("name") or None

        def work(_: Any) -> dict[str, Any]:
            return _project_json(registry.add(source, name=name), jobs)

        return start(f"add:{source}", f"Add project {source}", work)

    # --- issues -------------------------------------------------------------------

    @app.get("/api/projects/{name}/issues")
    async def list_issues(name: str) -> JSONResponse:
        store = issue_store(name)
        rows = []
        for issue in store.list():
            plan = store.load_plan(issue.id)
            rows.append({
                "id": issue.id, "title": issue.title, "source": issue.source, "url": issue.url,
                "plan": None if plan is None else ("approved" if plan.approved else plan.status),
                "evidence": (store.dir(issue.id) / "evidence.json").exists(),
                "pr": issue.pr_url,
            })  # fmt: skip
        return JSONResponse(rows)

    @app.post("/api/projects/{name}/issues")
    async def new_issue(name: str, body: dict[str, Any]) -> JSONResponse:
        title = str(body.get("title", "")).strip()
        if not title:
            raise HTTPException(400, "title is required")
        issue = issue_store(name).new_local(title, str(body.get("body", "")))
        return JSONResponse({"id": issue.id}, status_code=201)

    @app.post("/api/projects/{name}/issues/pull")
    async def pull_issues(name: str, body: dict[str, Any]) -> JSONResponse:
        repo = project(name).path
        numbers = [int(n) for n in body.get("numbers") or []]

        def work(_: Any) -> list[str]:
            slug = load_settings(repo).github
            if slug is None:
                raise ConfigError("no GitHub repo: set github: owner/repo in project.yaml")
            gh = GitHub(slug)
            found = [gh.issue(n) for n in numbers] if numbers else gh.issues()
            return [IssueStore(repo).save_github(data).id for data in found]

        return start(name, "Pull GitHub issues", work)

    @app.get("/api/projects/{name}/issues/{issue_id}")
    async def show_issue(name: str, issue_id: str) -> JSONResponse:
        store = issue_store(name)
        try:
            issue = store.get(issue_id)
        except ConfigError as exc:
            raise HTTPException(404, str(exc)) from exc
        plan_path = store.plan_path(issue_id)
        plan = store.load_plan(issue_id)
        evidence_md = store.dir(issue_id) / "evidence.md"
        evidence_json = store.dir(issue_id) / "evidence.json"
        pr_preview = None
        if evidence_md.exists():
            try:
                pr = prepare_pr(project(name).path, issue_id)
                pr_preview = {"title": pr.title, "base": pr.base, "head": pr.head,
                              "repo": pr.repo, "commands": pr.commands}  # fmt: skip
            except ConfigError as exc:
                pr_preview = {"error": str(exc)}
        return JSONResponse({
            "issue": {"id": issue.id, "title": issue.title, "body": issue.body,
                      "source": issue.source, "url": issue.url, "labels": list(issue.labels),
                      "pr": issue.pr_url, "branch": issue.branch},
            "plan": None if plan is None else {
                "text": plan_path.read_text(), "status": plan.status, "approved": plan.approved,
                "approved_by": plan.approved_by, "approved_at": plan.approved_at,
                "criteria": [{"id": c.id, "text": c.text} for c in plan.criteria],
                "tasks": [{"id": t.id, "title": t.title, "role": t.role, "intent": t.intent,
                           "criteria": list(t.criteria)} for t in plan.tasks],
            },
            "evidence": None if not evidence_md.exists() else {
                "markdown": evidence_md.read_text(),
                "ready": _json_field(evidence_json, "ready"),
            },
            "pr_preview": pr_preview,
            "job": _busy_json(jobs, name),
        })  # fmt: skip

    @app.put("/api/projects/{name}/issues/{issue_id}/plan")
    async def edit_plan(name: str, issue_id: str, body: dict[str, Any]) -> JSONResponse:
        store = issue_store(name)
        text = str(body.get("text", ""))
        try:
            plan = Plan.from_text(text)
            if plan.issue != issue_id:
                raise ConfigError(f"the plan is for {plan.issue}, not {issue_id}")
            plan.validate(set(load_roles(project(name).path)))
        except (ConfigError, ValueError) as exc:
            raise HTTPException(400, f"plan not saved: {exc}") from exc
        store.plan_path(issue_id).write_text(text)
        return JSONResponse({"status": plan.status, "approved": plan.approved})

    @app.post("/api/projects/{name}/issues/{issue_id}/plan")
    async def plan(name: str, issue_id: str, body: dict[str, Any] | None = None) -> JSONResponse:
        repo = project(name).path
        force = bool((body or {}).get("force"))

        def work(run: Any) -> dict[str, Any]:
            drafted, _ = plan_issue(repo, issue_id, force=force, run=run)
            return {"criteria": len(drafted.criteria), "tasks": len(drafted.tasks)}

        return start(name, f"Plan {issue_id}", work)

    @app.post("/api/projects/{name}/issues/{issue_id}/approve")
    async def approve(name: str, issue_id: str) -> JSONResponse:
        repo = project(name).path
        try:
            approved = IssueStore(repo).approve(issue_id, set(load_roles(repo)))
        except ConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
        return JSONResponse(
            {"approved_by": approved.approved_by, "approved_at": approved.approved_at}
        )

    @app.post("/api/projects/{name}/issues/{issue_id}/run")
    async def run(name: str, issue_id: str) -> JSONResponse:
        repo = project(name).path

        def work(run_forge: Any) -> dict[str, Any]:
            result = run_issue(repo, issue_id, run=run_forge)
            return {"ready": result.evidence.ready, "problems": result.evidence.problems}

        return start(name, f"Run {issue_id}", work)

    @app.post("/api/projects/{name}/issues/{issue_id}/pr")
    async def pull_request(name: str, issue_id: str, body: dict[str, Any]) -> JSONResponse:
        if body.get("confirm") is not True:
            raise HTTPException(400, "opening a pull request publishes the branch: confirm it")
        repo = project(name).path

        def work(_: Any) -> dict[str, Any]:
            return {"url": open_pr(repo, issue_id).url}

        return start(name, f"Open the pull request for {issue_id}", work)

    @app.get("/api/projects/{name}/issues/{issue_id}/files/{path:path}")
    async def issue_file(name: str, issue_id: str, path: str) -> FileResponse:
        root = issue_store(name).dir(issue_id).resolve()
        file = (root / path).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise HTTPException(404)
        return FileResponse(file)

    # --- jobs -----------------------------------------------------------------------

    @app.get("/api/jobs/{job_id}")
    async def job(job_id: str) -> JSONResponse:
        found = jobs.get(job_id)
        if found is None:
            raise HTTPException(404, f"no job {job_id}")
        return JSONResponse(found.to_json())

    @app.exception_handler(GitHubError)
    async def github_error(_: Request, exc: GitHubError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=502)

    return app


def _project_json(project: Project, jobs: JobRunner) -> dict[str, Any]:
    return {"name": project.name, "path": str(project.path), "url": project.url,
            "job": _busy_json(jobs, project.name)}  # fmt: skip


def _busy_json(jobs: JobRunner, project: str) -> dict[str, Any] | None:
    job = jobs.busy(project)
    return job.to_json() if job is not None else None


def _json_field(path: Path, key: str) -> Any:
    return json.loads(path.read_text()).get(key) if path.exists() else None
