"""MCP tools for coordination: agents ask for a decision, the coordinator gives one."""

from collections.abc import Callable
from typing import Any

from gitforge.mcp.server import Tool
from gitforge.mcp.tools import DECIDE_TOOL, REQUEST_TOOL

Handler = Callable[[str, dict[str, Any]], str]

_PAIRS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Agent id, e.g. dev-1."},
            "entity": {
                "type": "string",
                "description": "Entity id, e.g. shop/pricing.py::calculate_price.",
            },
        },
        "required": ["agent", "entity"],
    },
}


def coordination_tools(request: Handler, decide: Handler) -> list[Tool]:
    return [
        Tool(
            REQUEST_TOOL,
            "Ask GitForge's coordinator for a decision when your task conflicts with another "
            "agent's work in a way waiting cannot fix (e.g. your task contradicts theirs, or "
            "you need code they are changing to work differently). Blocks until the "
            "coordinator answers with an instruction for you.",
            {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "The conflict, and what you need, in a few sentences.",
                    },
                    "file_path": {"type": "string", "description": "File of the entity, if any."},
                    "entity_name": {
                        "type": "string",
                        "description": "Function, method or class the conflict is about, if any.",
                    },
                },
                "required": ["reason"],
            },
            request,
        ),
        Tool(
            DECIDE_TOOL,
            "Record your decision for the open case. GitForge applies the claim changes, "
            "returns each requesting agent its instruction, and delivers the others into the "
            "agents' next model calls. Call it once.",
            {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "One-line decision."},
                    "messages": {
                        "type": "object",
                        "description": "Agent id -> instruction for that agent.",
                        "additionalProperties": {"type": "string"},
                    },
                    "release": {**_PAIRS, "description": "Claims to take away."},
                    "grant": {**_PAIRS, "description": "Who gets an entity next."},
                },
                "required": ["summary", "messages"],
            },
            decide,
        ),
    ]
