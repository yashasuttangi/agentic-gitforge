"""Shared setup for forge-shell end-to-end tests: a project with a bare ``origin``, scripted
roles, settings for $0 runs, and a fake ``gh``."""

import json
import socket
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.issues.github import GH_ENV
from tests.conftest import TEST_COMMAND, git

PR_URL = "https://github.com/acme/shop/pull/7"


def make_project(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scripts: Mapping[str, Any],
    roles: dict[str, list[str]],
    issue: dict[str, Any],
    settings: dict[str, Any] | None = None,
) -> Path:
    """``scripts``: name -> scripted-agent steps (written to ``<tmp>/scripts/<name>.yaml``).
    ``roles``: role -> tools; each such role runs the script of the same name."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    state = repo / ".gitforge"
    (state / "roles").mkdir(parents=True)
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    for name, script in scripts.items():
        (script_dir / f"{name}.yaml").write_text(yaml.safe_dump(script, sort_keys=False))
    for role, tools in roles.items():
        data = {"name": role, "tools": tools, "script": str(script_dir / f"{role}.yaml")}
        if role == "qa":
            data["prompt"] = "Check {issue_id}.{ui}"
        (state / "roles" / f"{role}.yaml").write_text(yaml.safe_dump(data))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (state / "project.yaml").write_text(yaml.safe_dump({
        "github": "acme/shop", "coordinator": "memory", "proxy": {"upstream": "fake", "port": port},
        "merge": {"engine": "git", "verify": list(TEST_COMMAND)}, **(settings or {}),
    }))  # fmt: skip

    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
with open({str(tmp_path / "gh.log")!r}, "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["issue", "view"]:
    print(json.dumps({issue!r}))
elif args[:2] == ["pr", "create"]:
    print("Creating pull request...")
    print({PR_URL!r})
else:
    sys.exit("unexpected gh call")
""")
    gh.chmod(0o755)
    monkeypatch.setenv(GH_ENV, str(gh))
    return repo


def script_path(tmp_path: Path, name: str) -> str:
    return str(tmp_path / "scripts" / f"{name}.yaml")


def gh_calls(tmp_path: Path) -> list[list[str]]:
    return [json.loads(line) for line in (tmp_path / "gh.log").read_text().splitlines()]


def invoke(*args: str) -> str:
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output
