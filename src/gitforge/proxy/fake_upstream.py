"""A fake Anthropic upstream for $0 runs with scripted agents (DEVELOPMENT.md §10).

Answers ``POST /v1/messages`` with a short canned reply, as JSON or SSE.
"""

import json
from typing import Any

import httpx

REPLY = "OK (fake upstream)."
FAKE_UPSTREAM_URL = "http://fake-upstream.invalid"


def fake_upstream_transport() -> httpx.MockTransport:
    return httpx.MockTransport(handle_request)


def handle_request(request: httpx.Request) -> httpx.Response:
    if request.method != "POST" or request.url.path.rstrip("/") not in (
        "/v1/messages",
        "/v1/messages/count_tokens",
    ):
        return httpx.Response(404, json={"type": "error", "error": {"type": "not_found_error"}})
    body = json.loads(request.content or b"{}")
    input_tokens = max(1, len(request.content) // 4)
    if request.url.path.endswith("count_tokens"):
        return httpx.Response(200, json={"input_tokens": input_tokens})

    model = body.get("model", "fake")
    usage = {"input_tokens": input_tokens, "output_tokens": 5}
    if not body.get("stream"):
        return httpx.Response(200, json=_message(model, [{"type": "text", "text": REPLY}], usage))

    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": _message(model, [], {**usage, "output_tokens": 0})},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": REPLY}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage},
        {"type": "message_stop"},
    ]
    sse = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})


def _message(model: str, content: list[dict[str, str]], usage: dict[str, int]) -> dict[str, object]:
    return {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": "end_turn" if content else None,
        "usage": usage,
    }
