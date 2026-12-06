"""Coordinator instructions for agents that are not blocked in a tool call.

They are delivered the way staleness notices are: injected into the agent's next model call.
"""

import threading
from dataclasses import dataclass

OPEN_TAG = "<gitforge-coordinator>"
CLOSE_TAG = "</gitforge-coordinator>"


@dataclass(frozen=True)
class Message:
    case_id: str
    text: str


class Mailbox:
    def __init__(self) -> None:
        self._messages: dict[str, list[Message]] = {}
        self._lock = threading.Lock()

    def post(self, agent_id: str, case_id: str, text: str) -> None:
        with self._lock:
            self._messages.setdefault(agent_id, []).append(Message(case_id, text))

    def take(self, agent_id: str) -> list[Message]:
        """Messages for ``agent_id``, each returned once."""
        with self._lock:
            return self._messages.pop(agent_id, [])

    def pending(self, agent_id: str) -> list[Message]:
        with self._lock:
            return list(self._messages.get(agent_id, ()))


def render_messages(messages: list[Message]) -> str:
    lines = [f"{i}. ({m.case_id}) {m.text}" for i, m in enumerate(messages, start=1)]
    header = (
        "GitForge's coordinator decided how your work fits with the other agents'. "
        "Follow these instructions:"
    )
    return "\n\n".join([OPEN_TAG, header, *lines, CLOSE_TAG])
