"""The coordinator in a ``gitforge run``: its worktree, its prompt, and the agents' tools.

Kept out of ``forge.py``: the forge creates one :class:`CoordinatorRuntime` when the run
file configures ``coordination.coordinator``.
"""

import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from gitforge.config import AgentConfig
from gitforge.coordination.cases import (
    DEADLOCK,
    REQUEST,
    TIMEOUT,
    Case,
    CoordinationService,
    Request,
)
from gitforge.coordination.prompt import AgentSnapshot, render_case
from gitforge.coordination.tools import coordination_tools
from gitforge.events.models import MergeAccepted, WaitOutcome, WorkSubmitted
from gitforge.intent.claims import EntityNotFound, WaitResult
from gitforge.mcp.server import Tool, ToolError
from gitforge.merge.submit import CACHE_EXCLUDES
from gitforge.workspace.git import Git
from gitforge.workspace.worktrees import Worktree

if TYPE_CHECKING:
    from gitforge.agents.runner import AgentProcess
    from gitforge.forge import Forge


class CoordinatorRuntime:
    def __init__(self, forge: "Forge", config: AgentConfig) -> None:
        self.forge = forge
        self.config = config
        self.worktree: Worktree | None = None
        self.process: AgentProcess | None = None
        agent_ids = [a.id for a in forge.config.agents]
        self.service = CoordinationService(
            forge.claims,
            forge.mailbox,
            forge.bus,
            launch=self.launch,
            agents=agent_ids,
            on_granted=forge.update_workspace,
            answer_timeout_s=forge.config.coordination.timeout_s * 2
            + forge.config.coordination.wait_timeout_s,
        )

    def prepare(self, base: str) -> None:
        """The coordinator reads code in its own worktree, reset to the target branch for
        every case."""
        self.worktree = self.forge.worktrees.create(self.config.id, base)

    def tools(self) -> list[Tool]:
        return coordination_tools(self.request, self.decide)

    # --- escalations ------------------------------------------------------------------

    def escalate_wait(self, agent_id: str, result: WaitResult) -> str:
        """A wait that deadlocked or timed out: let the coordinator decide."""
        entity = result.entity_id
        if result.status is WaitOutcome.DEADLOCK:
            chain = " -> ".join([*result.cycle, result.cycle[0]])
            header = f"DEADLOCK: waiting for {entity} would deadlock ({chain})."
            kind, involved = DEADLOCK, result.cycle
            reason = f"Each agent in {chain} waits for an entity the next one holds."
        else:
            holders = ", ".join(result.holders) or "another agent"
            header = f"TIMED OUT: {entity} is still claimed by {holders} after "
            header += f"{int(result.waited_s)}s."
            kind, involved = TIMEOUT, [agent_id, *result.holders]
            reason = f"{holders} has held it for at least {int(result.waited_s)}s."
        request = Request(agent_id, kind, frozenset(involved) | {agent_id}, reason, entity)
        answer = self.service.escalate(request)
        return f"{header} GitForge asked the coordinator.\n{answer}"

    def request(self, agent_id: str, args: dict[str, Any]) -> str:
        """The ``request_coordination`` tool."""
        reason = str(args["reason"]).strip()
        if not reason:
            raise ToolError("reason is required: describe the conflict and what you need.")
        entity_id = None
        if args.get("file_path") and args.get("entity_name"):
            try:
                entity_id = self.forge.resolve_entity(
                    agent_id, str(args["file_path"]), str(args["entity_name"])
                )
            except EntityNotFound as exc:
                raise ToolError(str(exc)) from exc
        agents = frozenset({agent_id} | self._involved(entity_id))
        return self.service.escalate(Request(agent_id, REQUEST, agents, reason, entity_id))

    def decide(self, agent_id: str, args: dict[str, Any]) -> str:
        """The coordinator's ``resolve_case`` tool."""
        if agent_id != self.config.id:
            raise ToolError("only the coordinator can resolve cases")
        return self.service.decide(args)

    # --- running the coordinator --------------------------------------------------------

    def launch(self, case: Case) -> None:
        """Run the coordinator agent on ``case`` until it exits (or times out)."""
        assert self.worktree is not None, "prepare() first"
        forge = self.forge
        target = forge.config.target_branch
        git = Git(self.worktree.path)
        git.run("reset", "--hard", "--quiet", target)
        git.run("clean", "-fdq")
        snapshots = [self.snapshot(a) for a in case.agents if a in forge.agent_worktrees]
        prompt = render_case(case, snapshots, self.landed(), target)
        forge.run_dir.mkdir(parents=True, exist_ok=True)
        (forge.run_dir / f"{case.id}.md").write_text(prompt)  # what the coordinator was shown
        self.process = forge.runner.start(replace(self.config, task=prompt), self.worktree.path)
        try:
            self.process.process.wait(forge.config.coordination.timeout_s)
        except subprocess.TimeoutExpired:
            self.process.terminate()
        finally:
            self.process = None

    def stop(self) -> None:
        self.service.stop()
        process = self.process
        if process is not None:
            process.terminate()

    def snapshot(self, agent_id: str) -> AgentSnapshot:
        forge = self.forge
        config = next(a for a in forge.config.agents if a.id == agent_id)
        worktree = forge.agent_worktrees[agent_id]
        claims = forge.claims.active_claims()
        diff = Git(worktree.path).run(
            "diff", worktree.base_commit, "--", ".", *CACHE_EXCLUDES, check=False
        )
        return AgentSnapshot(
            agent_id=agent_id,
            task=config.task,
            holds=sorted(e for e, holder in claims.items() if holder == agent_id),
            waiting_for=forge.claims.waits().get(agent_id),
            changed=sorted(forge.tracker.changes_of(agent_id)),
            diff=diff,
        )

    def landed(self) -> list[str]:
        """``agent: message (commit)`` for every merge landed in this run so far."""
        collector = self.forge.collector
        messages = {e.submission_id: e.message for e in collector.of(WorkSubmitted)}
        return [
            f"{e.agent_id}: {messages.get(e.submission_id, '')} ({e.commit[:8]})"
            for e in collector.of(MergeAccepted)
        ]

    def _involved(self, entity_id: str | None) -> set[str]:
        """Agents a request concerns: around an entity, or every running agent."""
        forge = self.forge
        if entity_id is None:
            return {a for a, p in forge.processes.items() if p.returncode is None}
        involved = set(forge.claims.queue(entity_id))
        holder = forge.claims.active_claims().get(entity_id)
        if holder is not None:
            involved.add(holder)
        involved |= {a for a in forge.agent_worktrees if entity_id in forge.tracker.changes_of(a)}
        return involved
