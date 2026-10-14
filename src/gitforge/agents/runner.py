"""Launch agents as subprocesses: one worktree each, pointed at the proxy."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from gitforge.agents.presets import build_command
from gitforge.config import AgentConfig
from gitforge.workspace.worktrees import Worktree

RUN_DIR_ENV = "GITFORGE_RUN_DIR"
AGENT_ID_ENV = "GITFORGE_AGENT_ID"


@dataclass
class AgentProcess:
    config: AgentConfig
    worktree: Worktree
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

    def base_url(self, agent_id: str) -> str:
        return f"{self.proxy_url}/agents/{agent_id}"

    def start(self, agent: AgentConfig, worktree: Worktree) -> AgentProcess:
        """Start ``agent`` in its worktree; stdout and stderr go to ``<run_dir>/<id>.log``."""
        self.run_dir.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "ANTHROPIC_BASE_URL": self.base_url(agent.id),
            AGENT_ID_ENV: agent.id,
            RUN_DIR_ENV: str(self.run_dir),
            **agent.env,
        }
        log_path = self.run_dir / f"{agent.id}.log"
        with log_path.open("wb") as log_file:
            process = subprocess.Popen(
                build_command(agent),
                cwd=worktree.path,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        return AgentProcess(agent, worktree, process, log_path)
