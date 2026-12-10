"""Dashboard server: static UI plus a WebSocket that streams a run's event log.

The dashboard only consumes events (DEVELOPMENT.md §12). It reads the project database
read-only, so it can follow a live run from another process or replay any past run:

    GET  /            the UI
    GET  /api/runs    recorded runs, newest first
    WS   /ws?run=<id|latest>&after=<event id>
         -> {"type": "run", "run": {...}}            once the run is known
         -> {"type": "events", "events": [...]}      batches, in order, then live as they happen

With ``run=latest`` the stream switches to a newer run as soon as one starts.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from gitforge.serving import (
    EmbeddedServer,
    embedded_config,
    revalidate_ui,
    start,
    stop,
    versioned_page,
)
from gitforge.store.db import Database
from gitforge.store.recorder import events_after, runs

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_DASHBOARD_PORT = 8790
LATEST = "latest"

DbOpener = Callable[[], Database | None]


def create_dashboard_app(db_path: Path, poll_interval_s: float = 0.25) -> FastAPI:
    app = FastAPI(title="GitForge dashboard")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    revalidate_ui(app)

    @app.get("/")
    async def index() -> HTMLResponse:
        return versioned_page(STATIC_DIR / "index.html")

    @app.get("/api/runs")
    async def list_runs() -> JSONResponse:
        return JSONResponse(recorded_runs(db_path))

    @app.websocket("/ws")
    async def stream(websocket: WebSocket, run: str = LATEST, after: int = 0) -> None:
        await stream_events(websocket, db_path, run, after, poll_interval_s)

    return app


def recorded_runs(db_path: Path) -> list[dict[str, str]]:
    """Runs recorded in a project database, newest first (none if it does not exist yet)."""
    db = _opener(db_path)()
    if db is None:
        return []
    try:
        return runs(db)
    finally:
        db.close()


async def stream_events(
    websocket: WebSocket, db_path: Path, run: str, after: int, poll_interval_s: float = 0.25
) -> None:
    """The ``/ws`` protocol: stream ``run`` (or the latest run) until the client goes away or
    the server closes the connection on shutdown."""
    open_db = _opener(db_path)
    await websocket.accept()
    with contextlib.suppress(WebSocketDisconnect):
        cursor = after
        while True:
            info = await _wait_for_run(websocket, open_db, run, poll_interval_s)
            await websocket.send_json({"type": "run", "run": info})
            latest = run == LATEST
            await _follow(websocket, open_db, info["id"], cursor, poll_interval_s, latest)
            cursor = 0  # a newer run started: stream it from the beginning


def _opener(db_path: Path) -> DbOpener:
    def open_db() -> Database | None:
        return Database(db_path, readonly=True) if db_path.exists() else None

    return open_db


async def _pause(websocket: WebSocket, seconds: float) -> None:
    """Wait ``seconds``, raising ``WebSocketDisconnect`` as soon as the connection closes.

    Clients send nothing, so any message received is the disconnect.
    """
    try:
        message = await asyncio.wait_for(websocket.receive(), seconds)
    except TimeoutError:
        return
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))


async def _wait_for_run(
    websocket: WebSocket, open_db: DbOpener, wanted: str, poll_interval_s: float
) -> dict[str, str]:
    """The requested run (or the newest one), waiting until it has been recorded."""
    while True:
        db = open_db()
        if db is not None:
            try:
                for info in runs(db):
                    if wanted in (LATEST, info["id"]):
                        return info
            finally:
                db.close()
        await _pause(websocket, poll_interval_s)


async def _follow(
    websocket: WebSocket,
    open_db: DbOpener,
    run_id: str,
    after: int,
    poll_interval_s: float,
    follow_latest: bool,
) -> None:
    """Stream ``run_id``'s events; return when following the latest run and a newer one starts."""
    db = open_db()
    assert db is not None  # the run was found, so the database exists
    try:
        while True:
            batch = events_after(db, run_id, after)
            if batch:
                await websocket.send_json({"type": "events", "events": batch})
                after = batch[-1]["id"]
                continue
            if follow_latest and runs(db)[0]["id"] != run_id:
                return
            await _pause(websocket, poll_interval_s)
    finally:
        db.close()


async def serve_alongside[T](
    work: Awaitable[T],
    db_path: Path,
    host: str = "127.0.0.1",
    port: int = DEFAULT_DASHBOARD_PORT,
    on_ready: Callable[[str], None] | None = None,
    keep_open: bool = False,
) -> T:
    """Serve the dashboard while ``work`` (e.g. a run) executes in the same event loop.

    ``on_ready(url)`` is called once the dashboard is reachable. With ``keep_open`` the
    dashboard keeps serving after ``work`` finishes, until the process is interrupted
    (Ctrl+C cancels this coroutine; the dashboard then stops).
    """
    server = EmbeddedServer(embedded_config(create_dashboard_app(db_path), host, port))
    serving = await start(server)
    if on_ready is not None:
        on_ready(f"http://{host}:{port}")
    try:
        result = await work
        if keep_open:
            await asyncio.shield(serving)  # until Ctrl+C; the server then stops gracefully
        return result
    finally:
        await stop(server, serving)
