"""Launch agents as subprocesses: one worktree each, pointed at the proxy."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from gitforge.agents.presets import LaunchContext, build_command
from gitforge.config import AgentConfig

RUN_DIR_ENV = "GITFORGE_RUN_DIR"
AGENT_ID_ENV = "GITFORGE_AGENT_ID"
MCP_URL_ENV = "GITFORGE_MCP_URL"
MCP_TOOL_TIMEOUT_ENV = "MCP_TOOL_TIMEOUT"  # Claude Code: MCP tool timeout in milliseconds
DEFAULT_MCP_TOOL_TIMEOUT_MS = str(30 * 60 * 1000)


@dataclass
class AgentProcess:
    config: AgentConfig
    workdir: Path
    process: subprocess.Popen[bytes]
    log_path: Path

    @property
    def returncode(self) -> int | None:
        return self.process.poll()

    def terminate(self, timeout_s: float = 5.0) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout_s)
            except subprocess.TimeoutExpired:
                self.process.kill()


class AgentRunner:
    def __init__(self, proxy_url: str, run_dir: Path) -> None:
        self.proxy_url = proxy_url.rstrip("/")
        self.run_dir = run_dir

    def context(self, agent_id: str) -> LaunchContext:
        base = f"{self.proxy_url}/agents/{agent_id}"
        return LaunchContext(base_url=base, mcp_url=f"{base}/mcp")

    def start(self, agent: AgentConfig, workdir: Path) -> AgentProcess:
        """Start ``agent`` in ``workdir``; stdout and stderr go to ``<run_dir>/<id>.log``.

        The agent gets ``ANTHROPIC_BASE_URL`` (its proxy prefix) and ``GITFORGE_MCP_URL``.
        """
        self.run_dir.mkdir(parents=True, exist_ok=True)
        ctx = self.context(agent.id)
        env = {
            MCP_TOOL_TIMEOUT_ENV: DEFAULT_MCP_TOOL_TIMEOUT_MS,  # submit_work waits for tests
            **os.environ,
            "ANTHROPIC_BASE_URL": ctx.base_url,
            MCP_URL_ENV: ctx.mcp_url,
            AGENT_ID_ENV: agent.id,
            RUN_DIR_ENV: str(self.run_dir),
            **agent.env,
        }
        log_path = self.run_dir / f"{agent.id}.log"
        with log_path.open("ab") as log_file:
            process = subprocess.Popen(
                build_command(agent, ctx),
                cwd=workdir,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        return AgentProcess(agent, workdir, process, log_path)

    def run(self, agent: AgentConfig, workdir: Path, timeout_s: float) -> int:
        """Run ``agent`` to completion (e.g. the resolver); returns its exit code."""
        process = self.start(agent, workdir)
        try:
            return process.process.wait(timeout_s)
        except subprocess.TimeoutExpired:
            process.terminate()
            return -1
