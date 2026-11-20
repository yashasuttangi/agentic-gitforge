"""GitForge's MCP tools: claims (intent layer) and, when a merge queue runs, work submission."""

from collections.abc import Callable, Sequence
from typing import Any

from gitforge.intent.claims import ClaimResult, ClaimService, ClaimStatus, EntityNotFound
from gitforge.mcp.server import McpServer, Tool, ToolAccess, ToolError

SERVER_NAME = "gitforge"

CLAIM_TOOLS = ("claim_entity", "release_entity", "list_claims")
SUBMIT_TOOL = "submit_work"
PLAN_TOOL = "submit_plan"
CRITERIA_TOOL = "report_criteria"
SCREENSHOT_TOOL = "capture_screenshots"
TOOL_NAMES = (*CLAIM_TOOLS, SUBMIT_TOOL)  # offered to every run's agents (by role)

INSTRUCTIONS = (
    "You share this repository with other agents. Before editing a function, method or class, "
    "call claim_entity for it; if another agent holds it, coordinate or choose a different "
    "change. Release claims you no longer need with release_entity. When your task is done, "
    "call submit_work with a one-line summary; if it is rejected, fix the reported problem and "
    "submit again."
)
SUBMIT_INSTRUCTIONS = (
    "You share this repository with other agents. When your task is done, call submit_work "
    "with a one-line summary; if it is rejected, fix the reported problem and submit again."
)

Resolver = Callable[[str, str, str], str]  # (agent_id, file_path, entity_name) -> entity id
Submitter = Callable[[str, str], str]  # (agent_id, message) -> result text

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
) -> McpServer:
    """The MCP server agents connect to. The claim tools are offered only with ``claims``
    (``layers.claims``), ``submit_work`` only with a merge queue, and ``extra`` tools as given
    (e.g. ``submit_plan`` for a planning run). ``access`` limits tools per agent (its role)."""

    def entity(agent_id: str, args: dict[str, Any]) -> str:
        try:
            return resolve(agent_id, str(args["file_path"]), str(args["entity_name"]))
        except EntityNotFound as exc:
            raise ToolError(str(exc)) from exc

    tools = [] if claims is None else _claim_tools(claims, entity)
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


def _claim_tools(claims: ClaimService, entity: Callable[[str, dict[str, Any]], str]) -> list[Tool]:
    def claim(agent_id: str, args: dict[str, Any]) -> str:
        return describe_claim(claims.claim(agent_id, entity(agent_id, args)))

    def release(agent_id: str, args: dict[str, Any]) -> str:
        entity_id = entity(agent_id, args)
        if claims.release(agent_id, entity_id):
            return f"Released {entity_id}."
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
        return (
            f"{result.entity_id} is already claimed by {holders}. Coordinate or choose a "
            "different change; editing it anyway risks a conflict."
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


def _same_file(repo_relative: str, given: str) -> bool:
    """``given`` may be repo-relative or an absolute path inside a worktree."""
    return given == repo_relative or given.endswith("/" + repo_relative)
