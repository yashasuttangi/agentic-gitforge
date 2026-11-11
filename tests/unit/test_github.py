"""The gh wrapper, against a fake gh executable."""

import sys
from pathlib import Path

import pytest

from gitforge.issues.github import GitHub, GitHubError


def fake_gh(tmp_path: Path, script: str) -> str:
    path = tmp_path / "gh"
    path.write_text(f"#!{sys.executable}\nimport json, sys\nargs = sys.argv[1:]\n{script}\n")
    path.chmod(0o755)
    return str(path)


def test_issues_and_pull_requests(tmp_path: Path) -> None:
    gh = GitHub("acme/shop", fake_gh(tmp_path, """
if args[:2] == ["issue", "view"]:
    print(json.dumps({"number": int(args[2]), "title": "T", "repo": args[4]}))
elif args[:2] == ["issue", "list"]:
    print(json.dumps([{"number": 1}, {"number": 2}]))
elif args[:2] == ["pr", "create"]:
    print("Creating...\\nhttps://github.com/acme/shop/pull/3")
"""))  # fmt: skip
    assert gh.issue(5) == {"number": 5, "title": "T", "repo": "acme/shop"}
    assert [i["number"] for i in gh.issues()] == [1, 2]
    url = gh.create_pr("main", "feature", "Title", tmp_path / "body.md", cwd=tmp_path)
    assert url == "https://github.com/acme/shop/pull/3"


def test_errors(tmp_path: Path) -> None:
    failing = GitHub("acme/shop", fake_gh(tmp_path, "sys.exit('HTTP 404: Not Found')"))
    with pytest.raises(GitHubError, match="404"):
        failing.issue(1)
    with pytest.raises(GitHubError, match="GitHub CLI"):
        GitHub("acme/shop", str(tmp_path / "no-such-gh")).issue(1)
