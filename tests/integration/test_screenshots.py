"""UI settings, starting the app, and the screenshot tool (no browser needed here)."""

import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from gitforge.config import ConfigError
from gitforge.issues.tools import capture_screenshots_tool
from gitforge.mcp.server import ToolError
from gitforge.verify.screenshots import (
    AppError,
    Screenshot,
    ScreenshotService,
    UiSettings,
    page_slug,
    running_app,
)

SERVE = [sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1"]


def test_ui_settings() -> None:
    ui = UiSettings.from_dict({"start": SERVE, "pages": ["/", "/cart"], "viewport": {"width": 400}})
    assert (ui.pages, ui.width, ui.height, ui.url) == (
        ("/", "/cart"),
        400,
        800,
        "http://127.0.0.1:{port}",
    )
    cases: list[tuple[dict[str, Any], str]] = [
        ({}, "ui.start"),
        ({"start": SERVE, "pages": ["cart"]}, "ui.pages"),
        ({"start": SERVE, "colour": 1}, "unknown keys"),
    ]
    for bad, message in cases:
        with pytest.raises(ConfigError, match=message):
            UiSettings.from_dict(bad)


@pytest.mark.parametrize(
    ("page", "slug"), [("/", "index"), ("/cart?id=1", "cart-id-1"), ("/A/b/", "a-b")]
)
def test_page_slug(page: str, slug: str) -> None:
    assert page_slug(page) == slug


def test_running_app_serves_and_stops(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("hello")
    ui = UiSettings(start=tuple(SERVE))
    with running_app(ui, tmp_path, tmp_path / "app.log") as base:
        assert httpx.get(base + "/").text == "hello"
    with pytest.raises(httpx.ConnectError):
        httpx.get(base + "/", timeout=1)


def test_app_that_exits_or_never_answers(tmp_path: Path) -> None:
    crashing = UiSettings(start=(sys.executable, "-c", "print('boom'); raise SystemExit(3)"))
    with (
        pytest.raises(AppError, match=r"exited with code 3(.|\n)*boom"),
        running_app(crashing, tmp_path, tmp_path / "a.log"),
    ):
        pass
    silent = UiSettings(start=(sys.executable, "-c", "import time; time.sleep(30)"), timeout_s=1)
    with (
        pytest.raises(AppError, match="did not answer"),
        running_app(silent, tmp_path, tmp_path / "b.log"),
    ):
        pass
    missing = UiSettings(start=("no-such-command-gitforge",))
    with (
        pytest.raises(AppError, match="could not start"),
        running_app(missing, tmp_path, tmp_path / "c.log"),
    ):
        pass


class FakeService(ScreenshotService):
    def capture(self, pages=None, reviewed=False):  # type: ignore[no-untyped-def]
        if pages == ["/broken"]:
            raise AppError("the app exited with code 1")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for suffix in ("before", "after", "diff"):
            (self.out_dir / f"index-{suffix}.png").write_bytes(b"png")
        shot = Screenshot("/", "index-before.png", "index-after.png", "index-diff.png",
                          0.98, 0.012, False, reviewed)  # fmt: skip
        self.shots["/"] = shot
        return [shot]


def test_capture_tool_copies_images_into_the_agent_workspace(tmp_path: Path) -> None:
    service = FakeService(tmp_path, UiSettings(start=("x",)), "a" * 40, "b" * 40, tmp_path / "out")
    workspace = tmp_path / "qa"
    workspace.mkdir()
    tool = capture_screenshots_tool(service, lambda agent: workspace)
    text = tool.handler("qa", {})
    assert "SSIM 0.980, 1.2% of pixels changed" in text
    assert "gitforge-screenshots/index-diff.png" in text
    assert sorted(p.name for p in (workspace / "gitforge-screenshots").iterdir()) == [
        "index-after.png", "index-before.png", "index-diff.png",
    ]  # fmt: skip
    with pytest.raises(ToolError, match="Could not capture"):
        tool.handler("qa", {"pages": ["/broken"]})
