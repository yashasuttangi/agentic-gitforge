"""The protocol the desktop app relies on: ``gitforge app --sidecar`` announces its URL once
it is listening, and stops cleanly on a ``quit`` line (or when stdin closes)."""

import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest


def start(tmp_path: Path) -> tuple[subprocess.Popen[str], str]:
    env = {**os.environ, "GITFORGE_HOME": str(tmp_path / "home")}
    process = subprocess.Popen(
        [sys.executable, "-m", "gitforge.cli", "app", "--port", "0", "--no-open", "--sidecar"],
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert process.stdout is not None
    line = process.stdout.readline()
    assert line.startswith("GitForge app: http://127.0.0.1:"), line
    return process, line.split("GitForge app: ", 1)[1].strip()


@pytest.mark.parametrize("stop", ["quit", "close"])
def test_ready_line_then_clean_stop(tmp_path: Path, stop: str) -> None:
    process, url = start(tmp_path)
    try:
        base, token = url.split("/?token=")
        assert httpx.get(base + "/").status_code == 200  # already listening
        assert httpx.get(base + "/api/projects").status_code == 403
        assert httpx.get(base + "/api/projects", headers={"X-GitForge-Token": token}).json() == []
        assert process.stdin is not None
        if stop == "quit":
            process.stdin.write("quit\n")
            process.stdin.flush()
        else:
            process.stdin.close()  # the desktop app crashed
        assert process.wait(15) == 0
    finally:
        if process.poll() is None:
            process.kill()
