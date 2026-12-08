"""Wires the engine together for one ``gitforge run``.

worktrees ──► watchers ──► tracker ──► staleness engine ◄── branch monitor (target branch)
                     └──► perception (per-agent index)        ▲   ▲                 ▲
agents ──► proxy ──► StalenessHook: perceive ─► engine ───────┘   │                 │ lands
      └──► MCP endpoint ─┬► claim service ──► coordinator (Weave) ┘                 │
                         │   └► wait queue: hand-over once the holder's change lands ◄┤
                         ├► deadlock / timeout / request ─► coordinator agent (cases) │
                         └► submit_work ──► merge queue: merge ─► resolve ─► test ─┘
every component ──► event bus ──► SQLite recorder
"""

import asyncio
import functools
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI

from gitforge.agents.presets import LaunchContext, build_command
from gitforge.agents.roles import apply_role, load_roles
from gitforge.agents.runner import AgentProcess, AgentRunner
from gitforge.config import (
    FAKE_UPSTREAM,
    STATE_DIR,
    AgentConfig,
    MergeSettings,
    ProxySettings,
    RunConfig,
)
from gitforge.coordination.mailbox import Mailbox
from gitforge.coordination.runtime import CoordinatorRuntime
from gitforge.entities.versions import VersionStore
from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import (
    AgentExited,
    AgentIncomplete,
    AgentStarted,
    ClaimAcquired,
    EngineError,
    EntityChanged,
    MainUpdated,
    MergeAccepted,
    MergeRejected,
    ModelCallLogged,
    NoticeDelivered,
    NoticeDropped,
    RunStarted,
    StalenessDetected,
    WaitOutcome,
    WorkSubmitted,
)
from gitforge.intent.claims import ClaimService, resolve_entity
from gitforge.intent.coordinator import Coordinator, InMemoryCoordinator
from gitforge.intent.weave import WeaveCoordinator, require_weave
from gitforge.mcp.server import McpServer, Tool
from gitforge.mcp.tools import SUBMIT_TOOL, build_server, describe_wait
from gitforge.merge.engine import GitMergeEngine, MergeEngine, WeaveMergeEngine
from gitforge.merge.queue import MergeQueue
from gitforge.merge.resolver import AgentResolver
from gitforge.merge.submit import SubmissionService
from gitforge.merge.sync import describe_update, has_unlanded_change, update_from_target
from gitforge.perception.service import PerceptionService
from gitforge.proxy.app import create_app
from gitforge.proxy.calllog import CallLogWriter
from gitforge.proxy.fake_upstream import FAKE_UPSTREAM_URL, fake_upstream_transport
from gitforge.proxy.inject import StalenessHook
from gitforge.proxy.pricing import UsageTotals
from gitforge.proxy.providers import get_adapter
from gitforge.proxy.providers.base import Usage
from gitforge.serving import EmbeddedServer, embedded_config, start, stop
from gitforge.staleness.engine import StalenessEngine
from gitforge.store.db import Database, default_db_path
from gitforge.store.recorder import Recorder
from gitforge.verify.tests import CommandVerifier
from gitforge.workspace.git import Git
from gitforge.workspace.tracker import ChangeTracker, EntityChange, entity_changes_between
from gitforge.workspace.watcher import BranchMonitor, WorktreeWatcher
from gitforge.workspace.worktrees import INTEGRATION_DIR, Worktree, WorktreeManager

log = logging.getLogger(__name__)


_PLACEHOLDER_CONTEXT = LaunchContext(base_url="http://localhost", mcp_url="http://localhost/mcp")


def new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    agent_returncodes: dict[str, int]
    model_calls: int
    changes: int
    staleness_events: int
    notices_delivered: int
    notices_dropped: int
    errors: int
    claims: int
    predicted: int
    merges_accepted: int
    merges_rejected: int
    incomplete: dict[str, str] = field(default_factory=dict)  # agent id -> why
    usage: UsageTotals = field(default_factory=UsageTotals)  # tokens and cost of the run


def make_merge_engine(settings: MergeSettings, repo: Path, workdir: Path) -> MergeEngine:
    if settings.engine == "weave":
        return WeaveMergeEngine(repo, workdir)  # raises unless `gitforge init` was run
    return GitMergeEngine(repo, workdir)


def make_coordinator(kind: str, repo: Path) -> Coordinator:
    if kind == "weave":
        require_weave()
        return WeaveCoordinator(repo)
    return InMemoryCoordinator()


class Forge:
    """One run. ``extra_tools`` are offered on the MCP endpoint next to the built-in ones
    (e.g. ``submit_plan`` for a planning run); each agent sees only its role's tools."""

    def __init__(
        self, config: RunConfig, run_id: str | None = None, extra_tools: Sequence[Tool] = ()
    ) -> None:
        config = with_roles(config)
        self.config = config
        self.extra_tools = list(extra_tools)
        self.run_id = run_id or new_run_id()
        self.repo = config.repo
        self.state_dir = self.repo / STATE_DIR
        self.run_dir = self.state_dir / "runs" / self.run_id

        self.bus = EventBus()
        self.collector = EventCollector(self.bus)
        self.db = Database(default_db_path(self.repo))
        Recorder(self.db, self.run_id).attach(self.bus)

        self.versions = VersionStore()
        self.perception = PerceptionService(config.perception, self.versions)
        self.tracker = ChangeTracker(self.versions)
        self.engine = StalenessEngine(self.bus)
        coordinator = make_coordinator(config.coordinator, self.repo)
        self.claims = ClaimService(
            coordinator,
            self.engine,
            self.bus,
            announce_watchers=config.layers.notices,
            has_unlanded_change=self._has_unlanded_change,
        )
        self.mailbox = Mailbox()  # coordinator instructions for running agents
        self.coordinator: CoordinatorRuntime | None = None
        if config.coordination.coordinator is not None and config.layers.claims:
            self.coordinator = CoordinatorRuntime(self, config.coordination.coordinator)
        self.mcp = self._build_mcp()
        self.worktrees = WorktreeManager(self.repo, self.run_id)
        self.git = Git(self.repo)

        proxy = config.proxy
        self.runner = AgentRunner(f"http://{proxy.host}:{proxy.port}", self.run_dir)

        self.agent_worktrees: dict[str, Worktree] = {}
        self.watchers: list[WorktreeWatcher] = []
        self.monitor: BranchMonitor | None = None
        self.processes: dict[str, AgentProcess] = {}
        self.merge_queue: MergeQueue | None = None
        self.submissions: SubmissionService | None = None
        self._left_work: set[str] = set()  # agents whose leftover work GitForge submitted

    # --- setup ----------------------------------------------------------------

    def prepare(self) -> None:
        """Create worktrees and indexes and start watching. No agents run yet."""
        # Fail fast on bad configuration, before touching git.
        for agent in self.config.agents:
            build_command(agent, _PLACEHOLDER_CONTEXT)
        if self.config.merge.resolver is not None:
            build_command(self.config.merge.resolver, _PLACEHOLDER_CONTEXT)
        if self.coordinator is not None:
            build_command(self.coordinator.config, _PLACEHOLDER_CONTEXT)
        merge_engine = make_merge_engine(
            self.config.merge, self.repo, self.worktrees.root / INTEGRATION_DIR
        )
        base = self.git.rev_parse(self.config.target_branch)
        self.bus.publish(
            RunStarted(
                run_id=self.run_id,
                repo=str(self.repo),
                target_branch=self.config.target_branch,
                base_commit=base,
            )
        )
        for agent in self.config.agents:
            worktree = self.worktrees.create(agent.id, base)
            self.agent_worktrees[agent.id] = worktree
            self.perception.add_agent(agent.id, worktree.path)
            self.tracker.add_agent(agent.id, worktree.path, worktree.base_commit)
            self.engine.add_agent(agent.id)
            on_change = functools.partial(self.on_file_changed, agent.id)
            watcher = WorktreeWatcher(worktree.path, on_change)
            watcher.start()
            self.watchers.append(watcher)
        if self.coordinator is not None:
            self.coordinator.prepare(base)
        self.monitor = BranchMonitor(self.repo, self.config.target_branch, self.on_main_commit)
        self.monitor.start()
        self._start_merge_queue(merge_engine, base)

    def _start_merge_queue(self, engine: MergeEngine, base: str) -> None:
        settings = self.config.merge
        self.worktrees.create_integration(base)
        resolver = None
        if settings.resolver is not None:
            timeout = settings.verify_timeout_s

            def launch(agent: AgentConfig, workdir: Path) -> int:
                return self.runner.run(agent, workdir, timeout)

            resolver = AgentResolver(settings.resolver, launch)
        self.merge_queue = MergeQueue(
            self.repo,
            self.config.target_branch,
            engine,
            CommandVerifier(settings.verify_command, settings.verify_timeout_s),
            self.bus,
            resolver=resolver,
            intents={agent.id: agent.task for agent in self.config.agents},
            on_landed=self._on_landed,
            gate=self.config.layers.gate,
        )
        self.merge_queue.start()
        self.submissions = SubmissionService(
            self.merge_queue, self.agent_worktrees, self.config.target_branch
        )
        self.mcp = self._build_mcp(submit=self.submit_work)

    def agent_workdir(self, agent_id: str) -> Path:
        """The worktree of a running agent."""
        return self.agent_worktrees[agent_id].path

    def add_tools(self, tools: Sequence[Tool]) -> None:
        """Offer more MCP tools (call before the run starts)."""
        self.extra_tools.extend(tools)
        self.mcp = self._build_mcp()

    def wait_for_release(self, agent_id: str, entity_id: str) -> str:
        """The ``wait_for_release`` tool: wait for the claim, then bring the previous
        holder's landed work into the agent's worktree and describe what changed. A wait that
        would deadlock or timed out goes to the coordinator, when one is configured."""
        timeout = self.config.coordination.wait_timeout_s
        result = self.claims.wait_for(agent_id, entity_id, timeout)
        if result.status is WaitOutcome.GRANTED and agent_id in self.agent_worktrees:
            return describe_wait(result, self.update_workspace(agent_id, entity_id))
        unsettled = result.status in (WaitOutcome.DEADLOCK, WaitOutcome.TIMED_OUT)
        if unsettled and self.coordinator is not None:
            return self.coordinator.escalate_wait(agent_id, result)
        return describe_wait(result)

    def update_workspace(self, agent_id: str, entity_id: str) -> str:
        """Merge the target branch into ``agent_id``'s worktree after it was handed
        ``entity_id``; returns what the agent is told about it."""
        worktree = self.agent_worktrees[agent_id].path
        target = self.config.target_branch
        try:
            sync = update_from_target(worktree, agent_id, target)
            return describe_update(sync, worktree, entity_id, target)
        except Exception as exc:
            log.exception("failed to update %s's workspace from %s", agent_id, target)
            self.bus.publish(EngineError(source=f"wait:{agent_id}", message=repr(exc)))
            return f"(GitForge could not update your workspace from {target}: {exc})"

    def submit_work(self, agent_id: str, message: str) -> str:
        """The ``submit_work`` tool: commit, merge, test, land; returns the agent's report."""
        assert self.submissions is not None
        return self.submissions.describe(agent_id, self.submissions.submit(agent_id, message))

    def build_proxy(self, transport: httpx.AsyncBaseTransport | None = None) -> uvicorn.Server:
        proxy = self.config.proxy
        app = self.build_app(transport)
        return EmbeddedServer(embedded_config(app, proxy.host, proxy.port))

    def build_app(self, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
        """The proxy app with the staleness hook attached (call after :meth:`prepare`)."""
        settings = self.config.proxy
        upstream_url = settings.upstream_url
        if upstream_url == FAKE_UPSTREAM:
            upstream_url = FAKE_UPSTREAM_URL  # never contacted: the transport answers in-process
            transport = transport or fake_upstream_transport()
        proxy = ProxySettings(
            upstream_url=upstream_url,
            provider=settings.provider,
            host=settings.host,
            port=settings.port,
            log_dir=self.state_dir / "logs",
        )
        hook = StalenessHook(
            get_adapter(proxy.provider),
            self.perception,
            self.engine,
            self.versions,
            self.bus,
            agent_ids=set(self.agent_worktrees),
            inject=self.config.layers.notices,
            mailbox=self.mailbox,
        )
        return create_app(
            proxy,
            transport=transport,
            writer=CallLogWriter(proxy.log_dir, session_id=self.run_id),
            hooks=hook,
            mcp=self.mcp,
        )

    # --- event handlers (called from watcher / monitor threads) --------------

    def on_file_changed(self, agent_id: str, file: str) -> None:
        """A file in ``agent_id``'s worktree changed: update its index and its changes."""
        try:
            self.perception.update_file(agent_id, file)
            self._apply_changes(self.tracker.update_file(agent_id, file))
        except Exception as exc:
            log.exception("failed to process %s for %s", file, agent_id)
            self.bus.publish(EngineError(source=f"watcher:{agent_id}", message=repr(exc)))

    def on_main_commit(self, old: str, new: str) -> None:
        """The target branch moved: record entity changes on it."""
        try:
            changes = entity_changes_between(self.git, old, new, self.versions)
            for entity_id, (before, after) in changes.items():
                self.engine.record_main_change(entity_id, before, after)
            changed = {entity_id: after for entity_id, (_, after) in changes.items()}
            self.bus.publish(MainUpdated(old_commit=old, new_commit=new, changed=changed))
        except Exception as exc:
            log.exception("failed to process target branch update %s..%s", old, new)
            self.bus.publish(EngineError(source="branch-monitor", message=repr(exc)))

    def sync(self) -> None:
        """Process pending file events and rescan every worktree (catches missed events)."""
        for watcher in self.watchers:
            watcher.flush()
        for agent_id in self.agent_worktrees:
            for change in self.tracker.scan(agent_id):
                self.perception.update_file(agent_id, change.file)
                self._apply_changes([change])
        if self.monitor is not None:
            self.monitor.poll()

    # --- running ----------------------------------------------------------------

    def run(self) -> RunSummary:
        """Prepare, serve the proxy, run every agent to completion, then shut down."""
        return asyncio.run(self.run_async())

    async def run_async(self, transport: httpx.AsyncBaseTransport | None = None) -> RunSummary:
        self.prepare()
        server = self.build_proxy(transport)
        serving: asyncio.Task[None] | None = None
        try:
            serving = await start(server)
            for agent in self.config.agents:
                worktree = self.agent_worktrees[agent.id]
                self.processes[agent.id] = self.runner.start(agent, worktree.path)
                self.bus.publish(
                    AgentStarted(
                        run_id=self.run_id,
                        agent_id=agent.id,
                        role=agent.role,
                        worktree=str(worktree.path),
                        branch=worktree.branch,
                        base_commit=worktree.base_commit,
                    )
                )
            await self._wait_for_agents()
            if self.merge_queue is not None:
                await asyncio.to_thread(self.merge_queue.drain)  # proxy stays up for the resolver
            self._flag_incomplete()
        finally:  # also on Ctrl+C, which cancels this coroutine
            self.claims.cancel_all()  # no tool call may keep the server from stopping
            if self.coordinator is not None:
                self.coordinator.stop()
            for process in self.processes.values():
                process.terminate()
            if serving is not None:
                await stop(server, serving)
            self.shutdown()
        return self.summary()

    def shutdown(self) -> None:
        """Stop watchers and the monitor after a final sync. Worktrees and branches are kept;
        claims are released."""
        if self.merge_queue is not None:
            self.merge_queue.stop()
        self.sync()
        for agent_id in self.agent_worktrees:
            self.claims.release_all(agent_id)
        for watcher in self.watchers:
            watcher.stop()
        if self.monitor is not None:
            self.monitor.stop()
        self.db.close()

    def summary(self) -> RunSummary:
        c = self.collector
        return RunSummary(
            run_id=self.run_id,
            agent_returncodes={e.agent_id: e.returncode for e in c.of(AgentExited)},
            model_calls=len(c.of(ModelCallLogged)),
            changes=len(c.of(EntityChanged)),
            staleness_events=len(c.of(StalenessDetected)),
            notices_delivered=len(c.of(NoticeDelivered)),
            notices_dropped=len(c.of(NoticeDropped)),
            errors=len(c.of(EngineError)),
            claims=len(c.of(ClaimAcquired)),
            predicted=sum(1 for e in c.of(StalenessDetected) if e.kind == "predicted"),
            merges_accepted=len(c.of(MergeAccepted)),
            merges_rejected=len(c.of(MergeRejected)),
            incomplete={e.agent_id: e.reason for e in c.of(AgentIncomplete)},
            usage=usage_totals(c.of(ModelCallLogged)),
        )

    # --- internals --------------------------------------------------------------

    async def _wait_for_agents(self) -> None:
        running = dict(self.processes)
        while running:
            for agent_id, process in list(running.items()):
                code = process.returncode
                if code is not None:
                    del running[agent_id]
                    self.bus.publish(AgentExited(agent_id=agent_id, returncode=code))
                    self.claims.agent_exited(agent_id)
                    self._submit_leftovers(agent_id)
            await asyncio.sleep(0.1)

    def _flag_incomplete(self) -> None:
        """After the merge queue drained: flag agents that submit work but landed none."""
        c = self.collector
        landed = {e.agent_id for e in c.of(MergeAccepted)}
        submitted = {e.agent_id for e in c.of(WorkSubmitted)}
        rejected = {e.agent_id for e in c.of(MergeRejected)}
        for agent in self.config.agents:
            if agent.id in landed or not self._submits_work(agent):
                continue
            if agent.id in self._left_work:
                reason = "it ended without submitting, and the work it left was not landed"
            elif agent.id in rejected:
                reason = "its last submission was not landed"
            elif agent.id in submitted:
                reason = "its submission had nothing new to merge"
            else:
                reason = "it ended without submitting any work"
            self.bus.publish(AgentIncomplete(agent_id=agent.id, reason=reason))

    @staticmethod
    def _submits_work(agent: AgentConfig) -> bool:
        return agent.tools is None or SUBMIT_TOOL in agent.tools

    def _submit_leftovers(self, agent_id: str) -> None:
        """Queue work an agent left unsubmitted when it exited (its outcome is recorded).
        Only for roles that submit work: a QA or planning agent's edits never merge."""
        agent = next(a for a in self.config.agents if a.id == agent_id)
        if not self._submits_work(agent):
            return
        if self.submissions is not None and self.submissions.has_unsubmitted_work(agent_id):
            self._left_work.add(agent_id)
            self.submissions.submit_async(agent_id, f"Work left by {agent_id} when it exited")

    def _on_landed(self) -> None:
        if self.monitor is not None:
            self.monitor.poll()  # notify other agents now, not at the next poll
        self.claims.settle()  # hand over claims whose holder's change has now landed

    def _has_unlanded_change(self, agent_id: str, entity_id: str) -> bool:
        worktree = self.agent_worktrees.get(agent_id)
        if worktree is None:
            return False
        return has_unlanded_change(
            worktree.path, worktree.base_commit, self.config.target_branch, entity_id
        )

    def _build_mcp(self, submit: Callable[[str, str], str] | None = None) -> McpServer:
        claims = self.claims if self.config.layers.claims else None
        agents = [*self.config.agents]
        if self.config.merge.resolver is not None:
            agents.append(self.config.merge.resolver)
        extra = list(self.extra_tools)
        if self.coordinator is not None:
            agents.append(self.coordinator.config)
            extra += self.coordinator.tools()
        allowed = {a.id: a.tools for a in agents}
        return build_server(
            claims,
            self.resolve_entity,
            submit,
            extra=extra,
            access=lambda agent_id: allowed.get(agent_id, ()),
            wait=self.wait_for_release,
        )

    def resolve_entity(self, agent_id: str, file_path: str, name: str) -> str:
        return resolve_entity(self.perception, agent_id, file_path, name)

    def _apply_changes(self, changes: list[EntityChange]) -> None:
        for change in changes:
            self.bus.publish(
                EntityChanged(
                    agent_id=change.agent_id,
                    entity_id=change.entity_id,
                    base_version=change.base_version,
                    new_version=change.new_version,
                )
            )
            self.engine.record_change(
                change.agent_id, change.entity_id, change.base_version, change.new_version
            )


def usage_totals(calls: Sequence[ModelCallLogged]) -> UsageTotals:
    totals = UsageTotals()
    for call in calls:
        usage = Usage(
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            cache_creation_input_tokens=call.cache_write_tokens,
            cache_read_input_tokens=call.cache_read_tokens,
        )
        totals.add(usage, call.cost_usd)
    return totals


def with_roles(config: RunConfig) -> RunConfig:
    """``config`` with each agent's tools and instructions filled in from its role."""
    roles = load_roles(config.repo)
    resolver = config.merge.resolver
    coordinator = config.coordination.coordinator
    return replace(
        config,
        agents=tuple(apply_role(a, roles) for a in config.agents),
        merge=replace(config.merge, resolver=apply_role(resolver, roles) if resolver else None),
        coordination=replace(
            config.coordination,
            coordinator=apply_role(coordinator, roles) if coordinator else None,
        ),
    )


def run_log_path(repo: Path, run_id: str, agent_id: str) -> Path:
    """Where an agent's proxied model calls are logged for a run."""
    return repo / STATE_DIR / "logs" / agent_id / f"{run_id}.jsonl"
