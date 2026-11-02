"""A fake Anthropic upstream for $0 runs with scripted agents (DEVELOPMENT.md §10).

Answers ``POST /v1/messages`` with a short canned reply, as JSON or SSE. Like a model that
reads what it is sent, the reply repeats the title of every GitForge notice in the latest user
message, so scripted agents can react to notices (see ``gitforge.agents.scripted``).
"""

import json
from typing import Any

import httpx

from gitforge.staleness.notices import notice_titles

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
    reply = reply_to(body)
    usage = {"input_tokens": input_tokens, "output_tokens": max(5, len(reply) // 4)}
    if not body.get("stream"):
        return httpx.Response(200, json=_message(model, [{"type": "text", "text": reply}], usage))

    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": _message(model, [], {**usage, "output_tokens": 0})},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": reply}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage},
        {"type": "message_stop"},
    ]
    sse = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})


def reply_to(body: dict[str, Any]) -> str:
    """The canned reply, plus the titles of notices in the latest user message."""
    titles = notice_titles(_last_user_text(body.get("messages", [])))
    if not titles:
        return REPLY
    return REPLY + "\n\nNoted GitForge notices:\n" + "\n".join(titles)


def _last_user_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content", "")
            if isinstance(content, str):
                return content
            return "\n".join(
                str(block.get("text", ""))
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
    return ""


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
