"""Minimal MCP server (Streamable HTTP transport, JSON responses, no sessions).

Each POST carries one JSON-RPC message; requests get a JSON response, notifications get
none. Tools are registered as :class:`Tool` objects, so features add tools without touching
the protocol code. The HTTP route lives in the proxy (``/agents/<agent_id>/mcp``), and the
URL identifies the agent (docs/decisions/0008-claims-via-gitforge-mcp.md).
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from gitforge import __version__

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

# JSON-RPC error codes
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


class ToolError(Exception):
    """A tool failed in a way the agent should read (returned with ``isError: true``)."""


ToolHandler = Callable[[str, dict[str, Any]], str]  # (agent_id, arguments) -> text
ToolAccess = Callable[[str], Collection[str] | None]  # agent_id -> allowed tools (None: all)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler

    def spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class McpServer:
    """``access`` limits which tools each agent sees and may call (e.g. by its role)."""

    def __init__(
        self,
        name: str,
        tools: list[Tool],
        instructions: str = "",
        access: ToolAccess | None = None,
    ) -> None:
        self.name = name
        self.instructions = instructions
        self.tools = {tool.name: tool for tool in tools}
        self.access = access

    def tools_for(self, agent_id: str) -> list[Tool]:
        allowed = self.access(agent_id) if self.access is not None else None
        return [t for t in self.tools.values() if allowed is None or t.name in allowed]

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
                return _result(request_id, {"tools": [t.spec() for t in self.tools_for(agent_id)]})
            case "tools/call":
                return self._call_tool(agent_id, request_id, params)
            case method:
                return _error(request_id, METHOD_NOT_FOUND, f"unknown method: {method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        supported = SUPPORTED_PROTOCOL_VERSIONS
        return {
            "protocolVersion": requested if requested in supported else supported[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self.name, "version": __version__},
            "instructions": self.instructions,
        }

    def _call_tool(self, agent_id: str, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        tool = {t.name: t for t in self.tools_for(agent_id)}.get(str(params.get("name")))
        if tool is None:
            return _error(request_id, INVALID_PARAMS, f"unknown tool: {params.get('name')}")
        try:
            text = tool.handler(agent_id, params.get("arguments") or {})
        except KeyError as exc:
            return _error(request_id, INVALID_PARAMS, f"missing argument: {exc.args[0]}")
        except ToolError as exc:
            return _result(request_id, _tool_text(str(exc), is_error=True))
        except Exception as exc:  # a failing service surfaces to the agent, not as a crash
            return _result(request_id, _tool_text(f"{tool.name} failed: {exc}", is_error=True))
        return _result(request_id, _tool_text(text))


def _tool_text(text: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
