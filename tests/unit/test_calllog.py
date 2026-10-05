from pathlib import Path

import pytest

from gitforge.proxy.calllog import CallLogWriter, CallRecord, read_calls
from gitforge.proxy.providers.base import Usage


def _record(agent_id: str = "dev-1") -> CallRecord:
    return CallRecord(
        agent_id=agent_id,
        provider="anthropic",
        method="POST",
        path="/v1/messages",
        status_code=200,
        stream=False,
        duration_ms=12,
        usage=Usage(input_tokens=7, output_tokens=3),
        request={"messages": [{"role": "user", "content": "hi ✓"}]},
        response={"content": []},
    )


def test_roundtrip_and_layout(tmp_path: Path) -> None:
    writer = CallLogWriter(tmp_path, session_id="s1")
    first, second = _record(), _record()
    path = writer.write(first)
    writer.write(second)
    writer.write(_record("qa-1"))

    assert path == tmp_path / "dev-1" / "s1.jsonl"
    assert (tmp_path / "qa-1" / "s1.jsonl").exists()
    assert list(read_calls(path)) == [first, second]


def test_invalid_record_reports_location(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"not": "a record"}\n')
    with pytest.raises(ValueError, match=r"bad\.jsonl:1"):
        list(read_calls(path))
