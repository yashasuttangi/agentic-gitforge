"""Proxy end-to-end against a fake upstream (no network)."""

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gitforge.config import ProxySettings
from gitforge.proxy.app import create_app
from gitforge.proxy.calllog import CallLogWriter, CallRecord, read_calls
from gitforge.proxy.providers.base import Usage
from tests.unit.test_anthropic import STREAM_EVENTS, sse

REQUEST = {
    "model": "claude-haiku-5-5",
    "max_tokens": 100,
    "messages": [{"role": "user", "content": "hello"}],
}
JSON_RESPONSE = {
    "id": "msg_1",
    "type": "message",
    "content": [{"type": "text", "text": "hi"}],
    "usage": {"input_tokens": 9, "output_tokens": 2},
}


class FakeUpstream:
    """Records requests and replies with JSON or SSE depending on ``stream``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": 5})
        if json.loads(request.content).get("stream"):
            return httpx.Response(
                200, content=sse(STREAM_EVENTS), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=JSON_RESPONSE, headers={"request-id": "req_1"})


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def writer(tmp_path: Path) -> CallLogWriter:
    return CallLogWriter(tmp_path, session_id="test")


@pytest.fixture
def client(upstream: FakeUpstream, writer: CallLogWriter) -> Iterator[TestClient]:
    settings = ProxySettings(upstream_url="https://upstream.test")
    app = create_app(settings, transport=httpx.MockTransport(upstream), writer=writer)
    with TestClient(app) as test_client:
        yield test_client


def _logged(writer: CallLogWriter, agent_id: str) -> list[CallRecord]:
    path = writer.path_for(agent_id)
    return list(read_calls(path)) if path.exists() else []


def test_non_streaming_call_is_forwarded_and_logged(
    client: TestClient, upstream: FakeUpstream, writer: CallLogWriter
) -> None:
    response = client.post(
        "/agents/dev-1/v1/messages", json=REQUEST, headers={"x-api-key": "secret"}
    )
    assert response.status_code == 200
    assert response.json() == JSON_RESPONSE
    assert response.headers["request-id"] == "req_1"

    forwarded = upstream.requests[0]
    assert str(forwarded.url) == "https://upstream.test/v1/messages"
    assert forwarded.headers["x-api-key"] == "secret"
    assert forwarded.headers["host"] == "upstream.test"

    [record] = _logged(writer, "dev-1")
    assert record.request == REQUEST
    assert record.response == JSON_RESPONSE
    assert record.usage == Usage(input_tokens=9, output_tokens=2)
    assert not record.stream


def test_streaming_call_passes_bytes_through_and_logs_usage(
    client: TestClient, writer: CallLogWriter
) -> None:
    with client.stream("POST", "/agents/dev-1/v1/messages", json={**REQUEST, "stream": True}) as r:
        body = b"".join(r.iter_bytes())
    assert r.headers["content-type"].startswith("text/event-stream")
    assert body == sse(STREAM_EVENTS)

    [record] = _logged(writer, "dev-1")
    assert record.stream
    assert record.usage == Usage(input_tokens=120, output_tokens=42, cache_read_input_tokens=30)
    assert record.response is not None
    assert record.response["content"][0] == {"type": "text", "text": "Let me look."}


def test_default_agent_and_non_model_calls(client: TestClient, writer: CallLogWriter) -> None:
    client.post("/v1/messages", json=REQUEST)
    response = client.post("/v1/messages/count_tokens", json=REQUEST)
    assert response.json() == {"input_tokens": 5}
    assert len(_logged(writer, "default")) == 1  # count_tokens is forwarded, not logged


def test_invalid_agent_id_is_rejected(client: TestClient) -> None:
    assert client.post("/agents/bad.id/v1/messages", json=REQUEST).status_code == 400


def test_upstream_failure_returns_502_and_is_logged(writer: CallLogWriter) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    app = create_app(ProxySettings(), transport=httpx.MockTransport(down), writer=writer)
    with TestClient(app) as test_client:
        response = test_client.post("/agents/dev-1/v1/messages", json=REQUEST)
    assert response.status_code == 502
    [record] = _logged(writer, "dev-1")
    assert record.status_code == 502
    assert record.error is not None


class InjectingHooks:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []
        self.completed: list[CallRecord] = []

    def before_forward(self, agent_id: str, call_id: str, request: dict[str, object]) -> str:
        self.seen.append((agent_id, call_id))
        return "NOTICE TEXT"

    def after_call(self, record: CallRecord, log_path: Path | None) -> None:
        self.completed.append(record)


def test_hooks_inject_text_and_see_completion(
    upstream: FakeUpstream, writer: CallLogWriter
) -> None:
    hooks = InjectingHooks()
    settings = ProxySettings(upstream_url="https://upstream.test")
    app = create_app(settings, transport=httpx.MockTransport(upstream), writer=writer, hooks=hooks)
    with TestClient(app) as test_client:
        test_client.post("/agents/dev-1/v1/messages", json=REQUEST)
        test_client.post("/agents/dev-1/v1/messages/count_tokens", json=REQUEST)

    sent = json.loads(upstream.requests[0].content)
    assert sent["messages"][-1]["content"][-1] == {"type": "text", "text": "NOTICE TEXT"}
    assert len(hooks.seen) == 1  # count_tokens is not a model call

    [record] = _logged(writer, "dev-1")
    assert record.request == REQUEST  # logged as the agent sent it
    assert record.injected == "NOTICE TEXT"
    assert record.id == hooks.seen[0][1] == hooks.completed[0].id


def test_failing_hook_does_not_block_the_call(
    upstream: FakeUpstream, writer: CallLogWriter
) -> None:
    class Broken(InjectingHooks):
        def before_forward(self, agent_id: str, call_id: str, request: dict[str, object]) -> str:
            raise RuntimeError("hook bug")

    app = create_app(
        ProxySettings(), transport=httpx.MockTransport(upstream), writer=writer, hooks=Broken()
    )
    with TestClient(app) as test_client:
        assert test_client.post("/agents/dev-1/v1/messages", json=REQUEST).status_code == 200
    assert json.loads(upstream.requests[0].content) == REQUEST
