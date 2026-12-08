"""Anthropic Messages API adapter (``POST /v1/messages``).

Reference: https://docs.anthropic.com/en/api/messages and .../messages-streaming
"""

import json
import logging
from typing import Any

from gitforge.proxy.providers.base import JSON, Usage
from gitforge.proxy.providers.sse import SSEParser

log = logging.getLogger(__name__)

MESSAGES_PATH = "/v1/messages"


class AnthropicAdapter:
    name = "anthropic"

    def is_model_call(self, method: str, path: str) -> bool:
        # Exact match: excludes /v1/messages/count_tokens and batch endpoints.
        return method.upper() == "POST" and path.rstrip("/") == MESSAGES_PATH

    def prompt_text(self, request: JSON) -> str:
        parts: list[str] = []
        _collect_text(request.get("system"), parts)
        for message in request.get("messages", []):
            if isinstance(message, dict):
                _collect_text(message.get("content"), parts)
        return "\n".join(parts)

    def usage_from_response(self, response: JSON) -> Usage:
        usage = Usage()
        _update_usage(usage, response.get("usage"))
        return usage

    def inject_text(self, request: JSON, text: str) -> JSON:
        """Append ``text`` as a text block to the last user message."""
        messages = list(request.get("messages", []))
        for i in range(len(messages) - 1, -1, -1):
            message = messages[i]
            if isinstance(message, dict) and message.get("role") == "user":
                content = message.get("content")
                blocks = [{"type": "text", "text": content}] if isinstance(content, str) else []
                if isinstance(content, list):
                    blocks = list(content)
                blocks.append({"type": "text", "text": text})
                messages[i] = {**message, "content": blocks}
                return {**request, "messages": messages}
        log.warning("no user message to inject into; notice not added")
        return request

    def stream_accumulator(self) -> "AnthropicStreamAccumulator":
        return AnthropicStreamAccumulator()


def _collect_text(content: Any, parts: list[str]) -> None:
    """Append every piece of model-visible text in a content value to ``parts``."""
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            _collect_text(block, parts)
    elif isinstance(content, dict):
        block_type = content.get("type")
        if block_type == "text":
            _collect_text(content.get("text"), parts)
        elif block_type == "thinking":
            _collect_text(content.get("thinking"), parts)
        elif block_type == "tool_use":
            # Tool arguments often carry code (e.g. an edit's old/new text).
            _collect_strings(content.get("input"), parts)
        elif block_type == "tool_result":
            _collect_text(content.get("content"), parts)
        # Images, documents, redacted thinking etc. carry no matchable text.


def _collect_strings(value: Any, parts: list[str]) -> None:
    """Append all string leaves of a JSON value."""
    if isinstance(value, str):
        parts.append(value)
    elif isinstance(value, list):
        for item in value:
            _collect_strings(item, parts)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_strings(item, parts)


def _update_usage(usage: Usage, data: Any) -> None:
    """Overwrite ``usage`` fields with any integer values present in ``data``."""
    if not isinstance(data, dict):
        return
    for field in (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    ):
        value = data.get(field)
        if isinstance(value, int):
            setattr(usage, field, value)
    breakdown = data.get("cache_creation")  # cache writes by TTL
    if isinstance(breakdown, dict) and isinstance(breakdown.get("ephemeral_1h_input_tokens"), int):
        usage.cache_write_1h_tokens = breakdown["ephemeral_1h_input_tokens"]
    if isinstance(data.get("speed"), str):
        usage.speed = data["speed"]


class AnthropicStreamAccumulator:
    """Rebuilds the final Message object and usage from a Messages SSE stream."""

    def __init__(self) -> None:
        self._parser = SSEParser()
        self._message: JSON | None = None
        self._blocks: dict[int, JSON] = {}
        self._partial_json: dict[int, str] = {}
        self._usage = Usage()

    def feed(self, chunk: bytes) -> None:
        for event in self._parser.feed(chunk):
            try:
                data = json.loads(event.data)
            except json.JSONDecodeError:
                log.warning("unparseable SSE data for event %r", event.event)
                continue
            if isinstance(data, dict):
                self._handle(data)

    def result(self) -> tuple[JSON | None, Usage]:
        if self._message is None:
            return None, self._usage
        message = dict(self._message)
        message["content"] = [self._blocks[i] for i in sorted(self._blocks)]
        return message, self._usage

    def _handle(self, data: JSON) -> None:
        kind = data.get("type")
        if kind == "message_start":
            self._message = dict(data.get("message") or {})
            _update_usage(self._usage, self._message.get("usage"))
        elif kind == "content_block_start":
            self._blocks[data["index"]] = dict(data.get("content_block") or {})
        elif kind == "content_block_delta":
            self._apply_delta(data["index"], data.get("delta") or {})
        elif kind == "content_block_stop":
            self._finish_block(data["index"])
        elif kind == "message_delta":
            if self._message is not None:
                self._message.update(data.get("delta") or {})
            _update_usage(self._usage, data.get("usage"))
        elif kind == "error":
            log.warning("upstream stream error: %s", data.get("error"))

    def _apply_delta(self, index: int, delta: JSON) -> None:
        block = self._blocks.setdefault(index, {})
        match delta.get("type"):
            case "text_delta":
                block["text"] = block.get("text", "") + delta.get("text", "")
            case "thinking_delta":
                block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
            case "signature_delta":
                block["signature"] = delta.get("signature", "")
            case "input_json_delta":
                self._partial_json[index] = self._partial_json.get(index, "") + delta.get(
                    "partial_json", ""
                )
            case "citations_delta":
                block.setdefault("citations", []).append(delta.get("citation"))

    def _finish_block(self, index: int) -> None:
        raw = self._partial_json.pop(index, None)
        if raw is None:
            return
        try:
            self._blocks[index]["input"] = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            log.warning("tool input for block %d is not valid JSON", index)
            self._blocks[index]["input"] = raw
