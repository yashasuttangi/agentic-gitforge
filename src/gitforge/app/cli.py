"""``gitforge app``: serve the app UI (projects, issues, dashboards) on this machine."""

import secrets
import socket
import webbrowser
from typing import Annotated

import typer
from rich.console import Console

from gitforge.app.environment import FROZEN, adopt_login_path, watch_stdin
from gitforge.serving import EmbeddedServer, embedded_config, start

READY_PREFIX = "GitForge app: "

console = Console()


def app_command(
    port: Annotated[int, typer.Option(help="Port (0: pick a free one).")] = 8791,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open a browser.")] = True,
    sidecar: Annotated[bool, typer.Option(hidden=True, help="Started by the desktop app.")] = False,
) -> None:
    """Open the GitForge app: projects, issues, plans, runs, evidence and live dashboards."""
    import asyncio

    from gitforge.app.server import create_app_server

    if sidecar or FROZEN:
        adopt_login_path()
    if port == 0:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
    token = secrets.token_urlsafe(24)
    server = EmbeddedServer(embedded_config(create_app_server(token=token), "127.0.0.1", port))
    url = f"http://127.0.0.1:{port}/?token={token}"
    if sidecar:
        watch_stdin(lambda: setattr(server, "should_exit", True))

    async def serve() -> None:
        serving = await start(server)  # listening before it is announced
        # The desktop app reads this line to find the server (keep its format).
        print(f"{READY_PREFIX}{url}", flush=True)
        if open_browser and not sidecar:
            webbrowser.open(url)
        await serving

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        console.print("\nStopped.")
