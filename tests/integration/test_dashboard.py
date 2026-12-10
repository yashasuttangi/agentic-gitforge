"""Dashboard server: runs API, static UI, and the WebSocket event stream."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from gitforge.dashboard.server import create_dashboard_app
from gitforge.events.bus import EventBus
from gitforge.events.models import AgentStarted, ClaimAcquired, RunStarted
from gitforge.store.db import Database
from gitforge.store.recorder import Recorder


def record_run(db: Database, run_id: str, agents: list[str]) -> None:
    bus = EventBus()
    Recorder(db, run_id).attach(bus)
    bus.publish(RunStarted(run_id=run_id, repo="/repo", target_branch="main", base_commit="c0"))
    for agent in agents:
        branch = f"gitforge/{run_id}/{agent}"
        bus.publish(AgentStarted(run_id=run_id, agent_id=agent, role="dev", worktree="/w",
                                 branch=branch, base_commit="c0"))  # fmt: skip


def test_static_ui_and_runs(tmp_path: Path) -> None:
    db_path = tmp_path / "gitforge.db"
    client = TestClient(create_dashboard_app(db_path))
    assert client.get("/api/runs").json() == []  # no database yet
    assert "GitForge" in client.get("/").text
    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert script.headers["cache-control"] == "no-cache"  # never an old app.js after an upgrade
    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    # links carry a content hash, so an old cached app.js can never be paired with this page
    assert re.search(r'src="static/app\.js\?v=[0-9a-f]{12}"', page.text)
    assert re.search(r'href="static/style\.css\?v=[0-9a-f]{12}"', page.text)

    db = Database(db_path)
    record_run(db, "r1", ["dev-1"])
    record_run(db, "r2", ["dev-1"])
    assert [r["id"] for r in client.get("/api/runs").json()] == ["r2", "r1"]


def test_stream_replays_and_resumes(tmp_path: Path) -> None:
    db_path = tmp_path / "gitforge.db"
    db = Database(db_path)
    record_run(db, "r1", ["dev-1", "dev-2"])
    client = TestClient(create_dashboard_app(db_path, poll_interval_s=0.01))

    with client.websocket_connect("/ws?run=r1") as ws:
        assert ws.receive_json() == {"type": "run", "run": client.get("/api/runs").json()[0]}
        batch = ws.receive_json()["events"]
        assert [e["type"] for e in batch] == ["RunStarted", "AgentStarted", "AgentStarted"]
        assert batch[1]["payload"]["agent_id"] == "dev-1"
        last = batch[-1]["id"]

    with client.websocket_connect(f"/ws?run=r1&after={last}") as ws:
        ws.receive_json()  # run
        bus = EventBus()
        Recorder(db, "r1").attach(bus)
        bus.publish(ClaimAcquired(agent_id="dev-2", entity_id="shop/pricing.py::calculate_price"))
        [event] = ws.receive_json()["events"]  # only the new event
        assert event["type"] == "ClaimAcquired" and event["id"] > last


def test_latest_follows_a_newer_run(tmp_path: Path) -> None:
    db_path = tmp_path / "gitforge.db"
    db = Database(db_path)
    record_run(db, "r1", ["dev-1"])
    client = TestClient(create_dashboard_app(db_path, poll_interval_s=0.01))
    with client.websocket_connect("/ws?run=latest") as ws:
        assert ws.receive_json()["run"]["id"] == "r1"
        ws.receive_json()  # r1's events
        record_run(db, "r2", ["dev-9"])
        assert ws.receive_json()["run"]["id"] == "r2"
        assert [e["type"] for e in ws.receive_json()["events"]] == ["RunStarted", "AgentStarted"]
