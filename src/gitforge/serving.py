"""Run uvicorn servers inside GitForge's own event loop.

uvicorn normally takes over SIGINT/SIGTERM while serving and stops itself, which would leave a
run waiting on agents that can no longer reach the proxy. Embedded servers leave signals to
GitForge: Ctrl+C cancels the run, whose cleanup stops agents and servers in order.
"""

import asyncio
import contextlib
import hashlib
import re
import signal
from collections.abc import Awaitable, Callable, Generator
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse

GRACEFUL_SHUTDOWN_S = 3
"""Upper bound on waiting for open connections (e.g. dashboard tabs) when stopping."""


def revalidate_ui(app: FastAPI) -> None:
    """Make browsers recheck the UI files (pages, app.js, style.css) on every load.

    Without a Cache-Control header, browsers may reuse a cached app.js for hours, so after an
    upgrade a page could load the new HTML with the old script and stylesheet and break. With
    ``no-cache`` they revalidate each time; the ETag makes an unchanged file a cheap 304.
    """

    @app.middleware("http")
    async def no_cache(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.method == "GET" and "/api/" not in request.url.path:
            response.headers.setdefault("Cache-Control", "no-cache")
        return response


_ASSET_LINK = re.compile(r'((?:/)?static/)([\w.-]+\.(?:js|css))"')


def versioned_page(page: Path) -> HTMLResponse:
    """``page`` with ``?v=<content hash>`` on its ``static/*.js`` and ``*.css`` links.

    A changed script or stylesheet gets a new URL, so a browser can never pair the page with a
    copy it cached before an upgrade, even one cached without any Cache-Control header.
    """
    root = page.parent

    def stamp(match: re.Match[str]) -> str:
        asset = root / match.group(2)
        if not asset.is_file():
            return match.group(0)
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()[:12]
        return f'{match.group(1)}{match.group(2)}?v={digest}"'

    html = _ASSET_LINK.sub(stamp, page.read_text())  # hashing on each load: about 1 ms
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


def embedded_config(app: Any, host: str, port: int) -> uvicorn.Config:
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S,
    )


class EmbeddedServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield  # leave signal handling to the host process


async def start(server: uvicorn.Server) -> "asyncio.Task[None]":
    """Start ``server`` and return its task once it accepts connections."""
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()  # re-raise startup errors (e.g. port in use)
            raise RuntimeError("server exited during startup")
        await asyncio.sleep(0.05)
    return task


async def stop(server: uvicorn.Server, task: "asyncio.Task[None]") -> None:
    server.should_exit = True
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def cancel_on_sigterm[T](work: Awaitable[T]) -> T:
    """Await ``work``; ``kill <pid>`` cancels it, so its cleanup runs as it does on Ctrl+C.

    (Ctrl+C itself is handled by ``asyncio.run``. SIGTERM is handled here so it also works
    when SIGINT is ignored, e.g. for background jobs.)
    """
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        return await work
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
