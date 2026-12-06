"""GitForge's MCP tools: claims (intent layer) and, when a merge queue runs, work submission."""

from collections.abc import Callable, Sequence
from typing import Any

from gitforge.events.models import WaitOutcome
from gitforge.intent.claims import (
    ClaimResult,
    ClaimService,
    ClaimStatus,
    EntityNotFound,
    ReleaseStatus,
    WaitResult,
)
from gitforge.mcp.server import McpServer, Tool, ToolAccess, ToolError

SERVER_NAME = "gitforge"

WAIT_TOOL = "wait_for_release"
CLAIM_TOOLS = ("claim_entity", WAIT_TOOL, "release_entity", "list_claims")
SUBMIT_TOOL = "submit_work"
REQUEST_TOOL = "request_coordination"  # offered when a coordinator is configured
DECIDE_TOOL = "resolve_case"  # the coordinator's
PLAN_TOOL = "submit_plan"
CRITERIA_TOOL = "report_criteria"
SCREENSHOT_TOOL = "capture_screenshots"
TOOL_NAMES = (*CLAIM_TOOLS, SUBMIT_TOOL, REQUEST_TOOL)  # offered to run agents (by role)

UNATTENDED = (
    "You run unattended: nobody will read questions or answer them, so never stop to ask for "
    "input. Make reasonable decisions yourself and carry on until your task is done."
)
INSTRUCTIONS = (
    "You share this repository with other agents. " + UNATTENDED + " Before editing a "
    "function, method or class, call claim_entity for it. If another agent holds it, call "
    "wait_for_release: it returns once the claim is yours, with your workspace updated to "
    "include the other agent's landed change, so continue from there. Release claims you no "
    "longer need with release_entity. When your task is done, call submit_work with a "
    "one-line summary; if it is rejected, fix the reported problem and submit again."
)
SUBMIT_INSTRUCTIONS = (
    "You share this repository with other agents. " + UNATTENDED + " When your task is done, "
    "call submit_work with a one-line summary; if it is rejected, fix the reported problem and "
    "submit again."
)
DEFAULT_WAIT_TIMEOUT_S = 300.0

Resolver = Callable[[str, str, str], str]  # (agent_id, file_path, entity_name) -> entity id
Submitter = Callable[[str, str], str]  # (agent_id, message) -> result text
Waiter = Callable[[str, str], str]  # (agent_id, entity id) -> result text (blocks)

_ENTITY_ARGS = {
    "type": "object",
    "properties": {
        "file_path": {"type": "string", "description": "File containing the entity."},
        "entity_name": {
            "type": "string",
            "description": "Function, class or method name, e.g. calculate_price or Cart.add_item.",
        },
    },
    "required": ["file_path", "entity_name"],
}


def build_server(
    claims: ClaimService | None,
    resolve: Resolver,
    submit: Submitter | None = None,
    extra: Sequence[Tool] = (),
    access: ToolAccess | None = None,
    wait: Waiter | None = None,
) -> McpServer:
    """The MCP server agents connect to. The claim tools are offered only with ``claims``
    (``layers.claims``), ``submit_work`` only with a merge queue, and ``extra`` tools as given
    (e.g. ``submit_plan`` for a planning run). ``access`` limits tools per agent (its role).
    ``wait`` handles ``wait_for_release`` (default: wait, then report the outcome)."""

    def entity(agent_id: str, args: dict[str, Any]) -> str:
        try:
            return resolve(agent_id, str(args["file_path"]), str(args["entity_name"]))
        except EntityNotFound as exc:
            raise ToolError(str(exc)) from exc

    tools = [] if claims is None else _claim_tools(claims, entity, wait)
    if submit is not None:
        tools.append(
            Tool(
                SUBMIT_TOOL,
                "Submit your work for merging. GitForge commits your workspace, merges it into "
                "the target branch and runs the tests. Waits for the result: ACCEPTED, or "
                "REJECTED with the failure output so you can fix it and submit again.",
                {
                    "type": "object",
                    "properties": {
                        "message": {"type": "string", "description": "One-line summary."}
                    },
                    "required": ["message"],
                },
                lambda agent_id, args: submit(agent_id, str(args["message"])),
            )
        )
    tools.extend(extra)
    instructions = INSTRUCTIONS if claims is not None else SUBMIT_INSTRUCTIONS
    return McpServer(SERVER_NAME, tools, instructions, access)


def _claim_tools(
    claims: ClaimService, entity: Callable[[str, dict[str, Any]], str], wait: Waiter | None
) -> list[Tool]:
    def claim(agent_id: str, args: dict[str, Any]) -> str:
        return describe_claim(claims.claim(agent_id, entity(agent_id, args)))

    def wait_for(agent_id: str, args: dict[str, Any]) -> str:
        entity_id = entity(agent_id, args)
        if wait is not None:
            return wait(agent_id, entity_id)
        return describe_wait(claims.wait_for(agent_id, entity_id, DEFAULT_WAIT_TIMEOUT_S))

    def release(agent_id: str, args: dict[str, Any]) -> str:
        entity_id = entity(agent_id, args)
        match claims.request_release(agent_id, entity_id):
            case ReleaseStatus.RELEASED:
                return f"Released {entity_id}."
            case ReleaseStatus.DEFERRED:
                waiting = ", ".join(claims.queue(entity_id))
                return (
                    f"{entity_id} stays claimed by you until your change to it lands on the "
                    f"target branch: {waiting} will then get it and build on your version. "
                    "Submit your work with submit_work."
                )
        return f"You hold no claim on {entity_id}."

    def list_claims(agent_id: str, args: dict[str, Any]) -> str:
        active = sorted(claims.active_claims().items())
        if args.get("file_path"):
            wanted = str(args["file_path"])
            active = [(e, a) for e, a in active if _same_file(e.split("::", 1)[0], wanted)]
        if not active:
            return "No active claims."
        return "\n".join(f"{entity_id} (claimed by {holder})" for entity_id, holder in active)

    return [
        Tool(
            "claim_entity",
            "Claim a function, method or class before editing it, so other agents are warned. "
            "Returns whether you hold the claim or who does.",
            _ENTITY_ARGS,
            claim,
        ),
        Tool(
            WAIT_TOOL,
            "Wait for an entity another agent has claimed. Blocks until the claim is yours "
            "(GRANTED, with your workspace updated to include the other agent's landed change "
            "and a diff of what changed), or reports why waiting cannot help (TIMED OUT, "
            "DEADLOCK) and what to do instead.",
            _ENTITY_ARGS,
            wait_for,
        ),
        Tool(
            "release_entity",
            "Release a claim you hold once you no longer intend to change the entity.",
            _ENTITY_ARGS,
            release,
        ),
        Tool(
            "list_claims",
            "List current claims by all agents, optionally for one file.",
            {"type": "object", "properties": {"file_path": {"type": "string"}}},
            list_claims,
        ),
    ]


def describe_claim(result: ClaimResult) -> str:
    """The text an agent sees after claim_entity."""
    if result.status is ClaimStatus.REJECTED:
        holders = ", ".join(result.holders) or "another agent"
        queued = ""
        if result.waiting:
            queued = f" ({result.waiting} other agent{'s' if result.waiting > 1 else ''} waiting.)"
        return (
            f"{result.entity_id} is already claimed by {holders}.{queued} Call "
            f"{WAIT_TOOL} to wait for it: you get the claim once {holders} is done, with your "
            "workspace updated to include their change. Or choose a different change; editing "
            "it without the claim risks a conflict."
        )
    text = (
        f"You already hold {result.entity_id}."
        if result.status is ClaimStatus.ALREADY_HELD
        else f"Claimed {result.entity_id}."
    )
    if result.watchers:
        verb = "has" if len(result.watchers) == 1 else "have"
        watchers = ", ".join(result.watchers)
        text += f" Note: {watchers} {verb} this code in context and will be warned."
    return text


def describe_wait(result: WaitResult, update: str = "") -> str:
    """The text an agent sees after wait_for_release. ``update`` describes its workspace."""
    entity_id, holders = result.entity_id, ", ".join(result.holders) or "another agent"
    match result.status:
        case WaitOutcome.GRANTED:
            released = f" ({holders} released it)" if result.holders else ""
            return f"GRANTED: you now hold the claim on {entity_id}{released}. {update}".strip()
        case WaitOutcome.ALREADY_HELD:
            return f"GRANTED: you already hold the claim on {entity_id}."
        case WaitOutcome.TIMED_OUT:
            return (
                f"TIMED OUT: {entity_id} is still claimed by {holders} after "
                f"{int(result.waited_s)}s. Work on other parts of your task and call "
                f"{WAIT_TOOL} again later, or submit what you have with submit_work."
            )
        case WaitOutcome.DEADLOCK:
            chain = " -> ".join(["you", *result.cycle[1:], "you"])
            return (
                f"DEADLOCK: waiting for {entity_id} would never end: {chain} each wait for an "
                "entity the next one holds. Release the entities you hold that others wait for "
                "(release_entity), or finish and submit your work first; then wait again."
            )
    return "CANCELLED: the run is ending. Submit what you have with submit_work and stop."


def _same_file(repo_relative: str, given: str) -> bool:
    """``given`` may be repo-relative or an absolute path inside a worktree."""
    return given == repo_relative or given.endswith("/" + repo_relative)
