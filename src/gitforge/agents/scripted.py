"""Scripted fake agent: replays canned steps through the proxy (DEVELOPMENT.md §10).

Run as ``python -m gitforge.agents.scripted <script.yaml>`` inside a worktree, with
``ANTHROPIC_BASE_URL`` pointing at the proxy. Steps::

    steps:
      - prompt: Fix the bulk discount.      # send a model call...
        files: [shop/pricing.py]            # ...showing these files (cat -n style)
      - edit: {file: shop/pricing.py, old: "a", new: "b"}
      - write: {file: shop/pricing.py, content: "..."}             # replace a whole file
      - claim: {file: shop/pricing.py, entity: calculate_price}   # via GitForge's MCP endpoint
      - release: {file: shop/pricing.py, entity: calculate_price}
      - submit: {message: Add discount, expect: REJECTED}         # expect: prefix check
      - signal: dev-1-edited                # create a signal for other agents
      - wait: dev-1-edited                  # block until a signal exists
      - sleep: 0.5

Message history accumulates across prompts, like a real agent loop.
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

from gitforge.agents.runner import MCP_URL_ENV, RUN_DIR_ENV

WAIT_TIMEOUT_S = 60.0


class ScriptedAgent:
    def __init__(
        self,
        base_url: str,
        workdir: Path,
        signal_dir: Path,
        mcp_url: str | None = None,
        model: str = "scripted",
    ) -> None:
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=60.0)
        self.mcp_url = mcp_url
        self._rpc_id = 0
        self.workdir = workdir
        self.signal_dir = signal_dir
        self.model = model
        self.messages: list[dict[str, Any]] = []

    def run(self, steps: list[dict[str, Any]]) -> None:
        for step in steps:
            if "prompt" in step:
                self.prompt(str(step["prompt"]), [str(f) for f in step.get("files", [])])
            elif "edit" in step:
                self.edit(**step["edit"])
            elif "write" in step:
                (self.workdir / step["write"]["file"]).write_text(step["write"]["content"])
                print(json.dumps({"step": "write", "file": step["write"]["file"]}))
            elif "claim" in step:
                self.call_tool("claim_entity", _entity_args(step["claim"]))
            elif "release" in step:
                self.call_tool("release_entity", _entity_args(step["release"]))
            elif "submit" in step:
                spec = step["submit"]
                text = self.call_tool("submit_work", {"message": str(spec.get("message", ""))})
                expected = spec.get("expect")
                if expected and not text.startswith(str(expected)):
                    raise AssertionError(f"submit_work: expected {expected!r}, got {text!r}")
            elif "signal" in step:
                self.signal(str(step["signal"]))
            elif "wait" in step:
                self.wait(str(step["wait"]), float(step.get("timeout", WAIT_TIMEOUT_S)))
            elif "sleep" in step:
                time.sleep(float(step["sleep"]))
            else:
                raise ValueError(f"unknown step: {step}")

    def prompt(self, text: str, files: list[str]) -> dict[str, Any]:
        parts = [text]
        for file in files:
            lines = (self.workdir / file).read_text().splitlines()
            numbered = "\n".join(f"{i:6}\t{line}" for i, line in enumerate(lines, start=1))
            parts.append(f"Contents of {file}:\n{numbered}")
        self.messages.append({"role": "user", "content": "\n\n".join(parts)})
        response = self.client.post(
            "/v1/messages",
            json={"model": self.model, "max_tokens": 1024, "messages": self.messages},
        )
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        self.messages.append({"role": "assistant", "content": body.get("content", [])})
        print(json.dumps({"step": "prompt", "files": files, "status": response.status_code}))
        return body

    def edit(self, file: str, old: str, new: str) -> None:
        path = self.workdir / file
        text = path.read_text()
        if old not in text:
            raise ValueError(f"edit target not found in {file}: {old!r}")
        path.write_text(text.replace(old, new, 1))
        print(json.dumps({"step": "edit", "file": file}))

    def call_tool(self, tool: str, arguments: dict[str, str]) -> str:
        """Call a GitForge MCP tool and return its text result."""
        if self.mcp_url is None:
            raise RuntimeError(f"{MCP_URL_ENV} is not set; tools need GitForge's MCP endpoint")
        self._rpc_id += 1
        message = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        response = self.client.post(self.mcp_url, json=message, timeout=None)
        response.raise_for_status()
        result: dict[str, Any] = response.json()["result"]
        text = str(result["content"][0]["text"])
        print(json.dumps({"step": tool, "arguments": arguments, "result": text}))
        return text

    def signal(self, name: str) -> None:
        self.signal_dir.mkdir(parents=True, exist_ok=True)
        (self.signal_dir / name).touch()

    def wait(self, name: str, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while not (self.signal_dir / name).exists():
            if time.monotonic() > deadline:
                raise TimeoutError(f"signal {name!r} not received within {timeout_s}s")
            time.sleep(0.05)


def _entity_args(target: dict[str, str]) -> dict[str, str]:
    return {"file_path": target["file"], "entity_name": target["entity"]}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m gitforge.agents.scripted <script.yaml>", file=sys.stderr)
        return 2
    script = yaml.safe_load(Path(argv[0]).read_text())
    run_dir = Path(os.environ.get(RUN_DIR_ENV, "."))
    agent = ScriptedAgent(
        os.environ["ANTHROPIC_BASE_URL"],
        Path.cwd(),
        run_dir / "signals",
        mcp_url=os.environ.get(MCP_URL_ENV),
    )
    agent.run(script["steps"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
