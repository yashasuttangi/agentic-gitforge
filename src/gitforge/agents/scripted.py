"""Scripted fake agent: replays canned steps through the proxy (DEVELOPMENT.md §10).

Run as ``python -m gitforge.agents.scripted <script.yaml>`` inside a worktree, with
``ANTHROPIC_BASE_URL`` pointing at the proxy. Steps::

    steps:
      - prompt: Fix the bulk discount.      # send a model call...
        files: [shop/pricing.py]            # ...showing these files (cat -n style), or
                                            # {file: shop/pricing.py, entity: calculate_price}
                                            # to show one function, method or class
      - edit: {file: shop/pricing.py, old: "a", new: "b"}
      - write: {file: shop/pricing.py, content: "..."}             # replace a whole file
      - resolve: {file: shop/pricing.py, keep: both}  # drop conflict markers (both|ours|theirs)
      - claim: {file: shop/pricing.py, entity: calculate_price}   # via GitForge's MCP endpoint
      - release: {file: shop/pricing.py, entity: calculate_price}
      - submit: {message: Add discount, expect: REJECTED}         # expect: prefix check
      - call: {tool: report_criteria, arguments: {...}}          # any GitForge MCP tool
      - sync: main                          # merge the target branch into this worktree
      - signal: dev-1-edited                # create a signal for other agents
      - wait: dev-1-edited                  # block until a signal exists
        timeout: 20                         # seconds (default 60)
        optional: true                      # on timeout carry on instead of failing
      - sleep: 0.5
      - if: {notice: calculate_price}       # branch on what the agent has been told
        then: [...]
        else: [...]

Conditions (every key given must hold):

    notice: <entity>   a GitForge notice about this entity has arrived (qualified name or
                       full id); with ``kind: predicted|pending|confirmed``, of that kind
    claim: <status>    the last claim_entity was claimed | rejected | unavailable
    submit: <prefix>   the last submit_work result starts with this (e.g. REJECTED)
    signal: <name>     the signal exists

Notices reach the agent the way they reach a real model: the proxy injects them into the
request, and the fake upstream repeats their titles in its reply.

Message history accumulates across prompts, like a real agent loop.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

from gitforge.agents.runner import AGENT_ID_ENV, MCP_URL_ENV, RUN_DIR_ENV
from gitforge.entities.parser import parse_source
from gitforge.events.models import StalenessKind
from gitforge.staleness.notices import parse_notice_titles

WAIT_TIMEOUT_S = 60.0
CLAIM_TOOLS = ("claim_entity", "release_entity")


class ScriptedAgent:
    def __init__(
        self,
        base_url: str,
        workdir: Path,
        signal_dir: Path,
        mcp_url: str | None = None,
        model: str = "scripted",
        agent_id: str = "scripted",
    ) -> None:
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=60.0)
        self.mcp_url = mcp_url
        self._rpc_id = 0
        self.workdir = workdir
        self.signal_dir = signal_dir
        self.model = model
        self.agent_id = agent_id
        self.messages: list[dict[str, Any]] = []
        self.notices: list[tuple[StalenessKind, str]] = []  # (kind, entity id) received
        self.last_claim = ""
        self.last_submit = ""

    def run(self, steps: list[dict[str, Any]]) -> None:
        for step in steps:
            self.step(step)

    def step(self, step: dict[str, Any]) -> None:
        if "prompt" in step:
            self.prompt(str(step["prompt"]), list(step.get("files", [])))
        elif "edit" in step:
            self.edit(**step["edit"])
        elif "write" in step:
            (self.workdir / step["write"]["file"]).write_text(step["write"]["content"])
            print(json.dumps({"step": "write", "file": step["write"]["file"]}))
        elif "resolve" in step:
            self.resolve(**step["resolve"])
        elif "claim" in step:
            text = self.call_tool("claim_entity", _entity_args(step["claim"]))
            self.last_claim = _claim_status(text)
        elif "release" in step:
            self.call_tool("release_entity", _entity_args(step["release"]))
        elif "submit" in step:
            spec = step["submit"]
            text = self.call_tool("submit_work", {"message": str(spec.get("message", ""))})
            self.last_submit = text or ""
            expected = spec.get("expect")
            if expected and not self.last_submit.startswith(str(expected)):
                raise AssertionError(f"submit_work: expected {expected!r}, got {text!r}")
        elif "call" in step:
            spec = step["call"]
            text = self.call_tool(str(spec["tool"]), dict(spec.get("arguments") or {}))
            expected = spec.get("expect")
            if expected and not (text or "").startswith(str(expected)):
                raise AssertionError(f"{spec['tool']}: expected {expected!r}, got {text!r}")
        elif "sync" in step:
            self.sync(str(step["sync"]))
        elif "signal" in step:
            self.signal(str(step["signal"]))
        elif "wait" in step:
            timeout = float(step.get("timeout", WAIT_TIMEOUT_S))
            self.wait(str(step["wait"]), timeout, optional=bool(step.get("optional", False)))
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "if" in step:
            branch = "then" if self.holds(step["if"]) else "else"
            print(json.dumps({"step": "if", "condition": step["if"], "branch": branch}))
            self.run(list(step.get(branch, [])))
        else:
            raise ValueError(f"unknown step: {step}")

    # --- conditions -------------------------------------------------------------

    def holds(self, condition: dict[str, Any]) -> bool:
        unknown = set(condition) - {"notice", "kind", "claim", "submit", "signal"}
        if unknown:
            raise ValueError(f"unknown condition keys: {sorted(unknown)}")
        checks = []
        if "notice" in condition:
            checks.append(self.notified(str(condition["notice"]), condition.get("kind")))
        if "claim" in condition:
            checks.append(self.last_claim == str(condition["claim"]))
        if "submit" in condition:
            checks.append(self.last_submit.startswith(str(condition["submit"])))
        if "signal" in condition:
            checks.append((self.signal_dir / str(condition["signal"])).exists())
        return all(checks)

    def notified(self, entity: str, kind: str | None = None) -> bool:
        return any(
            _same_entity(entity_id, entity) and (kind is None or kind == notice_kind)
            for notice_kind, entity_id in self.notices
        )

    # --- actions ----------------------------------------------------------------

    def prompt(self, text: str, files: list[str | dict[str, str]]) -> dict[str, Any]:
        parts = [text, *(self.view(f) for f in files)]
        self.messages.append({"role": "user", "content": "\n\n".join(parts)})
        response = self.client.post(
            "/v1/messages",
            json={"model": self.model, "max_tokens": 1024, "messages": self.messages},
        )
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        content = body.get("content", [])
        self.messages.append({"role": "assistant", "content": content})
        reply = "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
        received = parse_notice_titles(reply)
        self.notices += received
        print(
            json.dumps(
                {
                    "step": "prompt",
                    "files": files,
                    "status": response.status_code,
                    "notices": [f"{kind}:{entity}" for kind, entity in received],
                }
            )
        )
        return body

    def view(self, target: str | dict[str, str]) -> str:
        """A file (or one entity of it) as a file-reading tool shows it: numbered lines."""
        file = target if isinstance(target, str) else target["file"]
        source = (self.workdir / file).read_text()
        lines = source.splitlines()
        first, last = 1, len(lines)
        if isinstance(target, dict) and "entity" in target:
            records = [
                r for r in parse_source(source.encode(), file) if r.qualname == target["entity"]
            ]
            if not records:
                raise ValueError(f"no entity {target['entity']!r} in {file}")
            first, last = records[0].start_line, records[0].end_line
        numbered = "\n".join(f"{i:6}\t{lines[i - 1]}" for i in range(first, last + 1))
        return f"Contents of {file} (lines {first}-{last}):\n{numbered}"

    def edit(self, file: str, old: str, new: str) -> None:
        path = self.workdir / file
        text = path.read_text()
        if old not in text:
            raise ValueError(f"edit target not found in {file}: {old!r}")
        path.write_text(text.replace(old, new, 1))
        print(json.dumps({"step": "edit", "file": file}))

    def resolve(self, file: str, keep: str = "both") -> None:
        """Resolve every conflict in ``file`` by keeping one side, or both (ours first)."""
        if keep not in ("both", "ours", "theirs"):
            raise ValueError(f"resolve: keep must be both, ours or theirs, not {keep!r}")
        path = self.workdir / file
        kept, section = [], "outside"
        for line in path.read_text().splitlines(keepends=True):
            if line.startswith("<<<<<<<"):
                section = "ours"
            elif line.startswith("|||||||") and section == "ours":
                section = "base"
            elif line.startswith("=======") and section in ("ours", "base"):
                section = "theirs"
            elif line.startswith(">>>>>>>") and section == "theirs":
                section = "outside"
            elif section == "outside" or (keep in (section, "both") and section != "base"):
                kept.append(line)
        path.write_text("".join(kept))
        print(json.dumps({"step": "resolve", "file": file, "keep": keep}))

    def sync(self, branch: str) -> None:
        """Bring the target branch's landed work into this worktree (``git merge``)."""
        if self._git("status", "--porcelain").stdout.strip():
            self._git("add", "--all")
            self._git("commit", "--quiet", "-m", f"Work in progress by {self.agent_id}")
        result = self._git("merge", "--no-edit", branch, check=False)
        print(json.dumps({"step": "sync", "branch": branch, "returncode": result.returncode}))
        if result.returncode != 0:
            raise RuntimeError(f"git merge {branch} failed:\n{result.stdout}{result.stderr}")

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        identity = f"user.name={self.agent_id}", f"user.email={self.agent_id}@gitforge.invalid"
        command = ["git", "-c", identity[0], "-c", identity[1], *args]
        return subprocess.run(
            command, cwd=self.workdir, capture_output=True, text=True, check=check
        )

    def call_tool(self, tool: str, arguments: dict[str, Any]) -> str | None:
        """Call a GitForge MCP tool and return its text result.

        Returns ``None`` for a claim tool the run does not offer (``layers.claims: false``).
        """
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
        body: dict[str, Any] = response.json()
        if "error" in body:
            if tool in CLAIM_TOOLS and "unknown tool" in str(body["error"].get("message")):
                print(json.dumps({"step": tool, "arguments": arguments, "result": None}))
                return None
            raise RuntimeError(f"{tool} failed: {body['error']}")
        text = str(body["result"]["content"][0]["text"])
        print(json.dumps({"step": tool, "arguments": arguments, "result": text}))
        return text

    def signal(self, name: str) -> None:
        self.signal_dir.mkdir(parents=True, exist_ok=True)
        (self.signal_dir / name).touch()

    def wait(self, name: str, timeout_s: float, optional: bool = False) -> None:
        deadline = time.monotonic() + timeout_s
        while not (self.signal_dir / name).exists():
            if time.monotonic() > deadline:
                if optional:
                    print(json.dumps({"step": "wait", "signal": name, "timed_out": True}))
                    return
                raise TimeoutError(f"signal {name!r} not received within {timeout_s}s")
            time.sleep(0.05)


def _entity_args(target: dict[str, str]) -> dict[str, str]:
    return {"file_path": target["file"], "entity_name": target["entity"]}


def _claim_status(text: str | None) -> str:
    if text is None:
        return "unavailable"
    return "rejected" if "is already claimed by" in text else "claimed"


def _same_entity(entity_id: str, wanted: str) -> bool:
    """``wanted`` is a full id (``file::name``) or a qualified name."""
    return entity_id == wanted or entity_id.split("::", 1)[-1] == wanted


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
        agent_id=os.environ.get(AGENT_ID_ENV, "scripted"),
    )
    agent.run(script["steps"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
