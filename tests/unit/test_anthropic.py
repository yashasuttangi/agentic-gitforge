import json
from typing import Any

from gitforge.proxy.providers.anthropic import AnthropicAdapter
from gitforge.proxy.providers.base import Usage

adapter = AnthropicAdapter()


def sse(events: list[dict[str, object]]) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


STREAM_EVENTS: list[dict[str, object]] = [
    {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": [],
            "stop_reason": None,
            "usage": {"input_tokens": 120, "output_tokens": 1, "cache_read_input_tokens": 30},
        },
    },
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "ping"},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Let me "}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "look."}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "content_block_start",
        "index": 1,
        "content_block": {"type": "tool_use", "id": "tu_1", "name": "read", "input": {}},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": '{"path": "shop/'},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": 'cart.py"}'},
    },
    {"type": "content_block_stop", "index": 1},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "tool_use", "stop_sequence": None},
        "usage": {"output_tokens": 42},
    },
    {"type": "message_stop"},
]


def test_is_model_call() -> None:
    assert adapter.is_model_call("POST", "/v1/messages")
    assert not adapter.is_model_call("POST", "/v1/messages/count_tokens")
    assert not adapter.is_model_call("GET", "/v1/models")


def test_prompt_text_collects_all_visible_text() -> None:
    request = {
        "system": [{"type": "text", "text": "SYSTEM"}],
        "messages": [
            {"role": "user", "content": "USER"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "THINK", "signature": "sig"},
                    {"type": "tool_use", "id": "t", "name": "edit",
                     "input": {"old": "OLD", "nested": ["NEW"]}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t",
                     "content": [{"type": "text", "text": "RESULT"}]},
                    {"type": "image", "source": {"type": "base64", "data": "IMAGEDATA"}},
                ],
            },
        ],
    }  # fmt: skip
    text = adapter.prompt_text(request)
    for part in ("SYSTEM", "USER", "THINK", "OLD", "NEW", "RESULT"):
        assert part in text
    assert "IMAGEDATA" not in text


def test_usage_from_response() -> None:
    usage = adapter.usage_from_response(
        {"usage": {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 3}}
    )
    assert usage == Usage(input_tokens=10, output_tokens=5, cache_creation_input_tokens=3)
    by_ttl = {"ephemeral_5m_input_tokens": 1, "ephemeral_1h_input_tokens": 2}
    split = adapter.usage_from_response(
        {"usage": {"cache_creation_input_tokens": 3, "speed": "fast", "cache_creation": by_ttl}}
    )
    assert (split.cache_write_1h_tokens, split.speed) == (2, "fast")


def test_stream_accumulator_rebuilds_message() -> None:
    acc = adapter.stream_accumulator()
    data = sse(STREAM_EVENTS)
    for i in range(0, len(data), 17):  # awkward chunk size on purpose
        acc.feed(data[i : i + 17])
    message, usage = acc.result()

    assert usage == Usage(input_tokens=120, output_tokens=42, cache_read_input_tokens=30)
    assert message is not None
    assert message["stop_reason"] == "tool_use"
    assert message["content"] == [
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "tu_1", "name": "read", "input": {"path": "shop/cart.py"}},
    ]


def test_stream_accumulator_without_message_start() -> None:
    message, usage = adapter.stream_accumulator().result()
    assert message is None
    assert usage == Usage()


def test_inject_text_appends_to_last_user_message() -> None:
    tool_result = {"type": "tool_result", "tool_use_id": "t", "content": "r"}
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        {"role": "user", "content": [tool_result]},
    ]
    injected = adapter.inject_text({"messages": messages}, "NOTICE")
    assert injected["messages"][2]["content"][-1] == {"type": "text", "text": "NOTICE"}
    assert injected["messages"][:2] == messages[:2]
    assert messages[2]["content"] == [tool_result]  # original not mutated


def test_inject_text_converts_string_content() -> None:
    injected = adapter.inject_text({"messages": [{"role": "user", "content": "hi"}]}, "N")
    assert injected["messages"][0]["content"] == [
        {"type": "text", "text": "hi"},
        {"type": "text", "text": "N"},
    ]
