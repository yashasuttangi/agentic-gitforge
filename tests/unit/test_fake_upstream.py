"""The fake upstream repeats notice titles, as a model that reads its prompt would."""

import json
from typing import Any

import httpx

from gitforge.proxy.fake_upstream import REPLY, handle_request

NOTICE = (
    "<gitforge-notice>\nGitForge: code you have seen is being changed.\n\n"
    "1. `shop/pricing.py::calculate_price` was changed on the target branch:\n```diff\n-a\n+b\n```"
    "\n</gitforge-notice>"
)


def _reply(messages: list[dict[str, Any]], stream: bool = False) -> str:
    body = {"model": "m", "max_tokens": 10, "messages": messages, "stream": stream}
    response = handle_request(httpx.Request("POST", "http://x/v1/messages", json=body))
    if not stream:
        return str(response.json()["content"][0]["text"])
    deltas = [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ") and "text_delta" in line
    ]
    return "".join(d["delta"]["text"] for d in deltas)


def test_plain_reply_without_notices() -> None:
    assert _reply([{"role": "user", "content": "hi"}]) == REPLY


def test_reply_repeats_notice_titles_of_the_latest_message() -> None:
    blocks = [{"type": "text", "text": "Continue."}, {"type": "text", "text": NOTICE}]
    for stream in (False, True):
        text = _reply([{"role": "user", "content": blocks}], stream=stream)
        assert "1. `shop/pricing.py::calculate_price` was changed on the target branch:" in text
        assert "-a" not in text  # titles only, not the diff
    older = [{"role": "user", "content": NOTICE}, {"role": "assistant", "content": "ok"},
             {"role": "user", "content": "next"}]  # fmt: skip
    assert _reply(older) == REPLY
