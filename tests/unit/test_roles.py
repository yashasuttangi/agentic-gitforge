"""Agent roles: built-in YAML, project overrides, prompts and launchers."""

from pathlib import Path

import pytest

from gitforge.agents.presets import LaunchContext, build_command
from gitforge.agents.roles import apply_role, load_roles, parse_role
from gitforge.config import AgentConfig, ConfigError
from gitforge.mcp.tools import CLAIM_TOOLS, REQUEST_TOOL, SUBMIT_TOOL

CTX = LaunchContext(base_url="http://x/agents/a", mcp_url="http://x/agents/a/mcp")


def test_built_in_roles() -> None:
    roles = load_roles()
    assert set(roles) == {"dev", "qa", "resolver", "planner", "coordinator"}
    assert roles["dev"].tools == (*CLAIM_TOOLS, SUBMIT_TOOL, REQUEST_TOOL)
    assert roles["qa"].tools == ("report_criteria", "capture_screenshots") and roles[
        "planner"
    ].tools == ("submit_plan",)
    assert roles["resolver"].tools == ()
    assert roles["coordinator"].tools == ("list_claims", "resolve_case")
    assert all(r.preset == "claude-code" and r.instructions for r in roles.values())


def test_project_roles_override_and_extend(tmp_path: Path) -> None:
    custom = tmp_path / ".gitforge/roles"
    custom.mkdir(parents=True)
    (custom / "qa.yaml").write_text("name: qa\ntools: [report_criteria]\nscript: bots/qa.yaml\n")
    (custom / "reviewer.yaml").write_text(
        "name: reviewer\ntools: [list_claims]\npreset: claude-code\nmodel: m\n"
        "prompt: 'Review {task_title} for {issue_id}'\n"
    )
    roles = load_roles(tmp_path)
    assert roles["qa"].script == (custom / "bots/qa.yaml").resolve()
    assert roles["reviewer"].render(task_title="T", issue_id="gh-1") == "Review T for gh-1"
    assert "dev" in roles


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"tools": []}, "'name' is required"),
        ({"name": "x", "color": "red"}, "unknown keys"),
        ({"name": "x", "prompt": "{nope}"}, "unknown placeholders"),
        ({"name": "x", "preset": "claude-code", "command": ["a"]}, "at most one"),
    ],
)
def test_invalid_roles(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_role(data, base_dir=Path("."), where="r.yaml")


def test_role_agent_and_launcher_override(tmp_path: Path) -> None:
    dev = load_roles()["dev"]
    agent = dev.agent("dev-t1", "Do it")
    assert (agent.role, agent.preset, agent.tools) == ("dev", "claude-code", dev.tools)
    command = build_command(agent, CTX)
    assert command[command.index("--append-system-prompt") + 1] == dev.instructions
    allowed = command[command.index("--allowedTools") + 1]
    assert "mcp__gitforge__submit_work" in allowed and "submit_plan" not in allowed

    scripted = dev.agent("dev-t1", "Do it", script=tmp_path / "s.yaml", model=None)
    assert (scripted.preset, scripted.script) == (None, tmp_path / "s.yaml")


def test_apply_role_fills_tools_and_instructions() -> None:
    roles = load_roles()
    qa = apply_role(AgentConfig(id="q", task="t", role="qa", preset="claude-code"), roles)
    assert (
        qa.tools == ("report_criteria", "capture_screenshots") and "QA reviewer" in qa.instructions
    )
    with pytest.raises(ConfigError, match="unknown role"):
        apply_role(AgentConfig(id="q", task="t", role="boss", preset="claude-code"), roles)
