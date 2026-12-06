"""The coordinator agent's task: the case, and what each agent involved is doing."""

from dataclasses import dataclass, field

from gitforge.coordination.cases import DEADLOCK, TIMEOUT, Case, Request

MAX_DIFF_CHARS = 4000


@dataclass(frozen=True)
class AgentSnapshot:
    agent_id: str
    task: str
    holds: list[str] = field(default_factory=list)
    waiting_for: str | None = None
    changed: list[str] = field(default_factory=list)  # entities changed, not landed yet
    diff: str = ""  # the agent's workspace against its starting point


def describe_request(request: Request) -> str:
    if request.kind == DEADLOCK:
        return (
            f"{request.agent_id} cannot wait for `{request.entity_id}`: that would deadlock. "
            f"{request.reason}"
        )
    if request.kind == TIMEOUT:
        waited = f"{request.agent_id} waited for `{request.entity_id}` and timed out."
        return f"{waited} {request.reason}"
    about = f" (about `{request.entity_id}`)" if request.entity_id else ""
    return f"{request.agent_id} asks for a decision{about}: {request.reason}"


def render_case(
    case: Case, agents: list[AgentSnapshot], landed: list[str], target_branch: str
) -> str:
    requests = "\n".join(f"- {describe_request(r)}" for r in case.requests)
    sections = [_render_agent(a) for a in agents]
    history = "\n".join(f"- {line}" for line in landed) or "- (nothing yet)"
    return "\n\n".join(
        [
            f"You coordinate coding agents that work in parallel on this repository. Each has "
            f"its own workspace and lands work on {target_branch} through a tested merge "
            f"queue. They run unattended and will follow your instructions. {case.id} needs "
            "a decision:",
            requests,
            "## Agents involved",
            *sections,
            f"## Already landed on {target_branch}",
            history,
            "## Decide",
            "Read the code if you need to (this workspace is the current "
            f"{target_branch}; do not change any files). Then call resolve_case once with:\n"
            "- summary: one line describing the decision;\n"
            "- messages: an instruction for each agent above, at least every requesting "
            "agent (what to do next, concretely);\n"
            "- release: claims to take away ({agent, entity}), e.g. to break a deadlock; the "
            "agent's unlanded change to that entity will conflict, so tell it what to do;\n"
            "- grant: who gets an entity next ({agent, entity}).\n"
            "Typical decisions: let one agent go first and tell the other to call "
            "wait_for_release and build on that change; move a piece of work from one agent "
            "to another; tell an agent to drop part of its task. Prefer keeping both intents. "
            "Use entity ids exactly as written here.",
        ]
    )


def _render_agent(agent: AgentSnapshot) -> str:
    lines = [f"### {agent.agent_id}", f"Task: {agent.task or '(not stated)'}"]
    lines.append(f"Holds: {', '.join(f'`{e}`' for e in agent.holds) or 'nothing'}")
    if agent.waiting_for:
        lines.append(f"Waiting for: `{agent.waiting_for}`")
    if agent.changed:
        lines.append(f"Changed, not landed: {', '.join(f'`{e}`' for e in agent.changed)}")
    if agent.diff:
        diff = agent.diff
        if len(diff) > MAX_DIFF_CHARS:
            diff = diff[:MAX_DIFF_CHARS] + "\n... (diff truncated)"
        lines.append(f"Its workspace changes:\n```diff\n{diff}\n```")
    return "\n".join(lines)
