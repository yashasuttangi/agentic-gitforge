"""`gitforge demo`: workspace creation and a full run."""

import re
import shutil
import socket
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.config import load_run_config
from gitforge.demo.setup import MARKER, DemoError, create_demo
from tests.conftest import git


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_create_demo_workspace(tmp_path: Path) -> None:
    workspace = create_demo(tmp_path / "demo", proxy_port=9555)
    assert git(workspace.repo, "log", "--format=%s") == "Sample shop"
    assert git(workspace.repo, "status", "--porcelain") == ""
    config = load_run_config(workspace.run_file)
    assert config.repo == workspace.repo
    assert [a.id for a in config.agents] == ["dev-1", "dev-2", "dev-3"]
    assert config.proxy.port == 9555 and config.proxy.upstream_url == "fake"
    expected = "weave" if shutil.which("weave") else "memory"
    assert (config.coordinator, workspace.weave is not None) == (expected, expected == "weave")


def test_create_demo_protects_existing_directories(tmp_path: Path) -> None:
    other = tmp_path / "mine"
    other.mkdir()
    (other / "notes.txt").write_text("keep me")
    with pytest.raises(DemoError, match="not created by `gitforge demo`"):
        create_demo(other, 9555, force=True)
    assert (other / "notes.txt").exists()

    demo = tmp_path / "demo"
    create_demo(demo, 9555)
    with pytest.raises(DemoError, match="--force"):
        create_demo(demo, 9555)
    create_demo(demo, 9555, force=True)
    assert (demo / MARKER).exists()


def test_demo_command_runs_the_showcase(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["demo", "--dir", str(tmp_path / "demo"), "--no-open", "--no-keep-open",
         "--port", str(_free_port()), "--dashboard-port", str(_free_port())],
        env={"COLUMNS": "200"},
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    for metric, value in (("merges accepted", 3), ("merges rejected", 1), ("engine errors", 0)):
        assert re.search(rf"{metric}\s*│\s*{value}\s*│", result.output), metric
