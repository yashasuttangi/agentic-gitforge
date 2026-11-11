"""Issues and plans, and their files."""

import hashlib
from dataclasses import dataclass, field, replace
from typing import Any

import yaml

from gitforge.config import AGENT_ID_PATTERN, ConfigError

FRONT_MATTER = "---\n"
LAUNCHER_KEYS = ("preset", "command", "script", "model")


class PlanError(ConfigError):
    pass


@dataclass(frozen=True)
class Issue:
    id: str
    title: str
    body: str = ""
    source: str = "local"  # "local" or "github"
    number: int | None = None  # GitHub issue number
    url: str | None = None
    labels: tuple[str, ...] = ()
    pr_url: str | None = None

    @property
    def branch(self) -> str:
        """The branch an issue's work lands on, and the pull request's head."""
        return f"gitforge/issue/{self.id}"

    def to_text(self) -> str:
        meta: dict[str, Any] = {"id": self.id, "title": self.title, "source": self.source}
        if self.number is not None:
            meta["number"] = self.number
        if self.url:
            meta["url"] = self.url
        if self.labels:
            meta["labels"] = list(self.labels)
        if self.pr_url:
            meta["pr"] = self.pr_url
        front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
        return f"{FRONT_MATTER}{front}{FRONT_MATTER}\n{self.body.strip()}\n"

    @classmethod
    def from_text(cls, text: str) -> "Issue":
        if not text.startswith(FRONT_MATTER):
            raise ConfigError("issue file must start with YAML front matter (---)")
        front, _, body = text[len(FRONT_MATTER) :].partition(FRONT_MATTER)
        meta = yaml.safe_load(front) or {}
        return cls(
            id=str(meta["id"]),
            title=str(meta["title"]),
            body=body.strip(),
            source=str(meta.get("source", "local")),
            number=meta.get("number"),
            url=meta.get("url"),
            labels=tuple(meta.get("labels") or ()),
            pr_url=meta.get("pr"),
        )


@dataclass(frozen=True)
class Criterion:
    id: str  # AC1, AC2, ...
    text: str


@dataclass(frozen=True)
class PlannedTask:
    id: str  # T1, T2, ...
    title: str
    intent: str
    role: str = "dev"
    criteria: tuple[str, ...] = ()
    agent: dict[str, Any] = field(default_factory=dict)  # launcher override: preset/command/...

    @property
    def agent_id(self) -> str:
        return f"{self.role}-{self.id.lower()}"


@dataclass(frozen=True)
class Plan:
    issue: str
    criteria: tuple[Criterion, ...]
    tasks: tuple[PlannedTask, ...]
    status: str = "draft"  # "draft" or "approved"
    drafted_by: str = ""
    approved_by: str | None = None
    approved_at: str | None = None
    approved_hash: str | None = None

    def content_hash(self) -> str:
        """Hash of what a human approves: criteria and tasks (not the approval stamp)."""
        content = {"criteria": [_criterion(c) for c in self.criteria],
                   "tasks": [_task(t) for t in self.tasks]}  # fmt: skip
        return hashlib.sha256(yaml.safe_dump(content, sort_keys=True).encode()).hexdigest()[:16]

    @property
    def approved(self) -> bool:
        return self.status == "approved" and self.approved_hash == self.content_hash()

    def approve(self, by: str, at: str) -> "Plan":
        return replace(self, status="approved", approved_by=by, approved_at=at,
                       approved_hash=self.content_hash())  # fmt: skip

    def criterion(self, criterion_id: str) -> Criterion | None:
        return next((c for c in self.criteria if c.id == criterion_id), None)

    def criteria_text(self, ids: tuple[str, ...] | None = None) -> str:
        chosen = [c for c in self.criteria if ids is None or c.id in ids]
        return "\n".join(f"- {c.id}: {c.text}" for c in chosen)

    def validate(self, roles: set[str]) -> None:
        if not self.criteria:
            raise PlanError("a plan needs at least one acceptance criterion")
        if not self.tasks:
            raise PlanError("a plan needs at least one task")
        known = {c.id for c in self.criteria}
        for ids, kind in (([c.id for c in self.criteria], "criterion"),
                          ([t.id for t in self.tasks], "task")):  # fmt: skip
            if len(ids) != len(set(ids)):
                raise PlanError(f"duplicate {kind} ids: {ids}")
        for task in self.tasks:
            if task.role not in roles:
                raise PlanError(f"task {task.id}: unknown role {task.role!r}")
            if task.role in ("planner", "qa", "resolver"):
                raise PlanError(f"task {task.id}: role {task.role!r} cannot take a task")
            if not AGENT_ID_PATTERN.match(task.agent_id):
                raise PlanError(f"task {task.id}: invalid id")
            missing = set(task.criteria) - known
            if missing:
                raise PlanError(f"task {task.id}: unknown criteria {sorted(missing)}")
            extra = set(task.agent) - set(LAUNCHER_KEYS)
            if extra:
                raise PlanError(f"task {task.id}: agent may only set {LAUNCHER_KEYS}")

    def to_text(self) -> str:
        data = {
            "issue": self.issue,
            "status": self.status,
            "drafted_by": self.drafted_by,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "approved_hash": self.approved_hash,
            "criteria": [_criterion(c) for c in self.criteria],
            "tasks": [_task(t) for t in self.tasks],
        }
        header = (
            "# Review and edit, then approve with `gitforge issue approve "
            f"{self.issue}`.\n# Editing an approved plan withdraws the approval.\n"
        )
        return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)

    @classmethod
    def from_text(cls, text: str) -> "Plan":
        data = yaml.safe_load(text) or {}
        try:
            return cls(
                issue=str(data["issue"]),
                criteria=tuple(Criterion(str(c["id"]), str(c["text"])) for c in data["criteria"]),
                tasks=tuple(
                    PlannedTask(
                        id=str(t["id"]),
                        title=str(t["title"]),
                        intent=str(t.get("intent", "")),
                        role=str(t.get("role", "dev")),
                        criteria=tuple(str(c) for c in t.get("criteria") or ()),
                        agent=dict(t.get("agent") or {}),
                    )
                    for t in data["tasks"]
                ),
                status=str(data.get("status", "draft")),
                drafted_by=str(data.get("drafted_by") or ""),
                approved_by=data.get("approved_by"),
                approved_at=data.get("approved_at"),
                approved_hash=data.get("approved_hash"),
            )
        except (KeyError, TypeError) as exc:
            raise PlanError(f"malformed plan: {exc!r}") from exc


def _criterion(c: Criterion) -> dict[str, str]:
    return {"id": c.id, "text": c.text}


def _task(t: PlannedTask) -> dict[str, Any]:
    data: dict[str, Any] = {"id": t.id, "title": t.title, "role": t.role, "intent": t.intent,
                            "criteria": list(t.criteria)}  # fmt: skip
    if t.agent:
        data["agent"] = dict(t.agent)
    return data
