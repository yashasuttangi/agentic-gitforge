import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gitforge.cli import app
from gitforge.proxy.calllog import CallLogWriter, CallRecord
from gitforge.proxy.providers.base import Usage
from tests.conftest import read_sample

runner = CliRunner()


def _write_log(tmp_path: Path, prompts: list[str]) -> Path:
    writer = CallLogWriter(tmp_path, session_id="s")
    for prompt in prompts:
        path = writer.write(
            CallRecord(
                agent_id="dev-1",
                provider="anthropic",
                method="POST",
                path="/v1/messages",
                status_code=200,
                stream=False,
                duration_ms=1,
                usage=Usage(input_tokens=1),
                request={"model": "m", "messages": [{"role": "user", "content": prompt}]},
                response=None,
            )
        )
    return path


def test_inspect_json(tmp_path: Path, sample_repo: Path) -> None:
    log = _write_log(tmp_path, ["no code here", read_sample("shop/discounts.py")])
    result = runner.invoke(app, ["inspect", str(log), "--repo", str(sample_repo), "--json"])
    assert result.exit_code == 0, result.output
    calls = json.loads(result.output)
    assert [len(c["entities"]) for c in calls] == [0, 3]
    assert {e["id"] for e in calls[1]["entities"]} == {
        "shop/discounts.py::Coupon",
        "shop/discounts.py::validate_coupon",
        "shop/discounts.py::best_coupon",
    }


def test_inspect_table(tmp_path: Path, sample_repo: Path) -> None:
    log = _write_log(tmp_path, [read_sample("shop/inventory.py")])
    result = runner.invoke(app, ["inspect", str(log), "--repo", str(sample_repo)])
    assert result.exit_code == 0, result.output
    assert "Inventory.reserve" in result.output


def test_usage_prices_a_run_from_its_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rich.console import Console

    from gitforge import cli

    monkeypatch.setattr(cli, "console", Console(width=200))  # no wrapping of the cost column
    usage = Usage(input_tokens=1_000_000, cache_read_input_tokens=1_000_000, output_tokens=100_000)
    for agent, model in (("dev-1", "claude-sonnet-5-5"), ("dev-2", "mystery-model")):
        writer = CallLogWriter(tmp_path / ".gitforge" / "logs", session_id="20261208-120000")
        writer.write(
            CallRecord(
                agent_id=agent,
                provider="anthropic",
                method="POST",
                path="/v1/messages",
                status_code=200,
                stream=True,
                duration_ms=1,
                usage=usage,
                request={"model": model},
                response=None,
            )
        )
    result = runner.invoke(app, ["usage", "--repo", str(tmp_path)], terminal_width=200)
    assert result.exit_code == 0, result.output
    assert "Run 20261208-120000" in result.output
    assert "$3.1000" in result.output  # $2 input + $0.10 cache reads + $1 output
    assert "+1 calls to unpriced models" in result.output
    missing = runner.invoke(app, ["usage", "--repo", str(tmp_path), "--run", "nope"])
    assert missing.exit_code != 0
