"""Ctrl+C and SIGTERM stop a run cleanly: agents are terminated and the process exits."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_demo(tmp_path: Path, *extra: str) -> subprocess.Popen[str]:
    def default_sigint() -> None:  # as in a terminal; background jobs inherit SIG_IGN
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    return subprocess.Popen(
        [sys.executable, "-m", "gitforge.cli", "demo", "--dir", str(tmp_path / "demo"),
         "--no-open", "--port", str(_free_port()), "--dashboard-port", str(_free_port()), *extra],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"}, preexec_fn=default_sigint,
    )  # fmt: skip


def _wait_for(process: subprocess.Popen[str], text: str, timeout_s: float = 60) -> str:
    assert process.stdout is not None
    seen = ""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        seen += line
        if text in line:
            return seen
    raise AssertionError(f"{text!r} not printed within {timeout_s}s:\n{seen}")


def _scripted_agents(demo: Path) -> int:
    result = subprocess.run(["pgrep", "-f", str(demo)], capture_output=True, text=True)
    return len([pid for pid in result.stdout.split() if pid != str(os.getpid())])


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_signal_during_run_stops_agents(tmp_path: Path, signum: int) -> None:
    demo = _start_demo(tmp_path, "--no-keep-open")
    _wait_for(demo, "Dashboard:")
    time.sleep(3)  # agents are mid-scenario
    sent = time.monotonic()
    demo.send_signal(signum)
    demo.wait(timeout=20)
    assert demo.returncode == 130  # interrupted, not finished
    assert time.monotonic() - sent < 10
    time.sleep(0.5)
    assert _scripted_agents(tmp_path / "demo") == 0


def test_ctrl_c_closes_kept_open_dashboard(tmp_path: Path) -> None:
    demo = _start_demo(tmp_path)  # --keep-open is the default
    _wait_for(demo, "Replay any time")
    demo.send_signal(signal.SIGINT)
    demo.wait(timeout=10)
    assert demo.returncode == 0  # closing the kept-open dashboard is the normal way out
