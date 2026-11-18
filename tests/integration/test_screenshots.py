"""UI settings and starting the app (no browser needed here)."""

import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from gitforge.config import ConfigError
from gitforge.verify.screenshots import (
    AppError,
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
