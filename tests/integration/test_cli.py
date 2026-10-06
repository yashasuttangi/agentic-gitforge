import json
from pathlib import Path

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
