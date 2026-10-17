"""MCP endpoint through which agents claim entities (see docs/decisions/0008).

Served by the proxy at ``/agents/<agent_id>/mcp`` using MCP's Streamable HTTP transport in its
simplest form: each POST carries one JSON-RPC message, and requests get a JSON response
(no server-initiated streams, no sessions). The URL identifies the agent.

This module only maps JSON-RPC messages to responses; the HTTP route lives in the proxy.
"""

from collections.abc import Callable
from typing import Any

from gitforge import __version__
from gitforge.intent.claims import ClaimResult, ClaimService, ClaimStatus, EntityNotFound

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_NAME = "gitforge"

# JSON-RPC error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

INSTRUCTIONS = (
    "You share this repository with other agents. Before editing a function, method or class, "
    "call claim_entity for it; if another agent holds it, coordinate or choose a different "
    "change. Release claims you no longer need with release_entity."
)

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

TOOLS: list[dict[str, Any]] = [
    {
        "name": "claim_entity",
        "description": (
            "Claim a function, method or class before editing it, so other agents are warned. "
            "Returns whether you hold the claim or who does."
        ),
        "inputSchema": _ENTITY_ARGS,
    },
    {
        "name": "release_entity",
        "description": "Release a claim you hold once you no longer intend to change the entity.",
        "inputSchema": _ENTITY_ARGS,
    },
    {
        "name": "list_claims",
        "description": "List current claims by all agents, optionally for one file.",
        "inputSchema": {
            "type": "object",
            "properties": {"file_path": {"type": "string"}},
        },
    },
]

Resolver = Callable[[str, str, str], str]  # (agent_id, file_path, entity_name) -> entity id


class McpServer:
    def __init__(self, claims: ClaimService, resolve: Resolver) -> None:
        self.claims = claims
        self.resolve = resolve

    def handle(self, agent_id: str, message: Any) -> dict[str, Any] | None:
        """Response to one JSON-RPC message, or ``None`` for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "expected a JSON-RPC 2.0 message")
        if "id" not in message:
            return None  # notification (e.g. notifications/initialized)
        request_id = message["id"]
        params = message.get("params") or {}
        match message.get("method"):
            case "initialize":
                return _result(request_id, self._initialize(params))
            case "ping":
                return _result(request_id, {})
            case "tools/list":
                return _result(request_id, {"tools": TOOLS})
            case "tools/call":
                return self._call_tool(agent_id, request_id, params)
            case method:
                return _error(request_id, METHOD_NOT_FOUND, f"unknown method: {method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        supported = SUPPORTED_PROTOCOL_VERSIONS
        version = requested if requested in supported else supported[0]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    def _call_tool(self, agent_id: str, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "list_claims":
                text = self._list_claims(args.get("file_path"))
            elif name in ("claim_entity", "release_entity"):
                file_path, entity_name = str(args["file_path"]), str(args["entity_name"])
                entity_id = self.resolve(agent_id, file_path, entity_name)
                if name == "claim_entity":
                    text = describe_claim(self.claims.claim(agent_id, entity_id))
                else:
                    released = self.claims.release(agent_id, entity_id)
                    text = (
                        f"Released {entity_id}."
                        if released
                        else f"You hold no claim on {entity_id}."
                    )
            else:
                return _error(request_id, INVALID_PARAMS, f"unknown tool: {name}")
        except KeyError as exc:
            return _error(request_id, INVALID_PARAMS, f"missing argument: {exc.args[0]}")
        except EntityNotFound as exc:
            return _result(request_id, _tool_text(str(exc), is_error=True))
        except Exception as exc:  # coordinator failures surface to the agent, not as a crash
            return _result(request_id, _tool_text(f"Claim service error: {exc}", is_error=True))
        return _result(request_id, _tool_text(text))

    def _list_claims(self, file_path: Any) -> str:
        claims = sorted(self.claims.active_claims().items())
        if file_path:
            wanted = str(file_path)
            claims = [(e, a) for e, a in claims if _same_file(e.split("::", 1)[0], wanted)]
        if not claims:
            return "No active claims."
        return "\n".join(f"{entity} (claimed by {agent})" for entity, agent in claims)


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
        text += (
            f" Note: {', '.join(result.watchers)} {verb} this code in context and will be warned."
        )
    return text


def _same_file(repo_relative: str, given: str) -> bool:
    """``given`` may be repo-relative or an absolute path inside a worktree."""
    return given == repo_relative or given.endswith("/" + repo_relative)


def _tool_text(text: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
