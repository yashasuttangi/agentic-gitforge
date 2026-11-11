"""GitHub through the ``gh`` CLI: read issues, open pull requests.

``gh`` handles authentication. ``GITFORGE_GH`` points at another executable (tests use a
fake ``gh``).
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

GH_ENV = "GITFORGE_GH"
ISSUE_FIELDS = "number,title,body,url,labels,state"


class GitHubError(RuntimeError):
    pass


class GitHub:
    def __init__(self, slug: str, executable: str | None = None) -> None:
        self.slug = slug  # owner/repo
        self.executable = executable or os.environ.get(GH_ENV, "gh")

    def issue(self, number: int) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(
            self._run("issue", "view", str(number), "--repo", self.slug, "--json", ISSUE_FIELDS)
        )
        return result

    def issues(self, state: str = "open", limit: int = 30) -> list[dict[str, Any]]:
        args = ["issue", "list", "--repo", self.slug, "--state", state, "--limit", str(limit)]
        result: list[dict[str, Any]] = json.loads(self._run(*args, "--json", ISSUE_FIELDS))
        return result

    def create_pr(self, base: str, head: str, title: str, body_file: Path, cwd: Path) -> str:
        """Open a pull request; returns its URL."""
        output = self._run(
            "pr", "create", "--repo", self.slug, "--base", base, "--head", head,
            "--title", title, "--body-file", str(body_file), cwd=cwd,
        )  # fmt: skip
        return output.strip().splitlines()[-1]

    def _run(self, *args: str, cwd: Path | None = None) -> str:
        try:
            result = subprocess.run(
                [self.executable, *args], cwd=cwd, capture_output=True, text=True, check=False
            )
        except FileNotFoundError as exc:
            raise GitHubError(
                f"{self.executable!r} not found: install the GitHub CLI (https://cli.github.com)"
            ) from exc
        if result.returncode != 0:
            raise GitHubError(f"gh {' '.join(args[:2])} failed: {result.stderr.strip()}")
        return result.stdout
