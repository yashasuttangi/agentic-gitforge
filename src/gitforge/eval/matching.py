"""Perception accuracy: precision and recall of the line matcher on labeled prompts.

Prompts are generated from a repo's own source in the shapes agents see code in (whole files,
single functions, truncated reads, reformatted snippets, diffs, grep output, plain mentions),
so the true context set of each prompt is known by construction.

Labeling rule: an entity is in a prompt's context when at least half of its own non-blank
lines (lines not inside a nested entity) appear in the prompt. A mention by name is not
seeing the code. The rule is independent of the matcher's thresholds, which count only
fingerprinted (non-trivial) lines.

Recorded sessions with hand-checked context sets (``tests/fixtures/sessions``) are scored the
same way, so real sessions labeled later join the same table.
"""

import difflib
import json
import math
import random
import textwrap
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from gitforge.config import PerceptionSettings
from gitforge.entities.models import EntityRecord
from gitforge.entities.parser import iter_python_files, parse_source
from gitforge.perception.index import FingerprintIndex, innermost_owners
from gitforge.perception.matcher import LineMatcher
from gitforge.perception.replay import context_sets
from gitforge.proxy.calllog import read_calls

VIEWS = {
    "whole-file": "a whole file, numbered (cat -n, an agent's file read)",
    "entity": "one function, method or class, numbered",
    "partial-30": "the first 30% of an entity (a truncated read)",
    "partial-70": "the first 70% of an entity",
    "reformatted": "an entity dedented in a markdown fence, arrow-numbered",
    "diff": "a unified diff of a one-line edit, 3 lines of context",
    "grep": "grep -n -A 6 output starting at an entity's first line",
    "mention": "prose naming an entity, without its code",
}
RECORDED = "recorded"
GREP_CONTEXT = 6


@dataclass(frozen=True)
class LabeledPrompt:
    repo: str
    view: str
    text: str
    truth: frozenset[str]


@dataclass
class Score:
    prompts: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, predicted: set[str], truth: set[str]) -> None:
        self.prompts += 1
        self.tp += len(predicted & truth)
        self.fp += len(predicted - truth)
        self.fn += len(truth - predicted)

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None


@dataclass(frozen=True)
class SourceFile:
    path: str
    lines: list[str]
    records: list[EntityRecord]

    def own_lines(self) -> dict[str, list[int]]:
        """Entity id -> its own non-blank line numbers."""
        owners = innermost_owners(self.records, len(self.lines))
        own: dict[str, list[int]] = {r.id: [] for r in self.records}
        for line_no, entity_id in owners.items():
            if self.lines[line_no - 1].strip():
                own[entity_id].append(line_no)
        return own

    def truth(self, shown: Iterable[int]) -> frozenset[str]:
        visible = set(shown)
        return frozenset(
            entity_id
            for entity_id, lines in self.own_lines().items()
            if lines and 2 * sum(1 for n in lines if n in visible) >= len(lines)
        )

    def numbered(self, first: int, last: int) -> str:
        return "\n".join(f"{i:6}\t{self.lines[i - 1]}" for i in range(first, last + 1))


def load_sources(root: Path) -> list[SourceFile]:
    """Non-test Python modules under ``root``."""
    files = []
    for path in iter_python_files(root):
        relative = path.relative_to(root).as_posix()
        if relative.startswith("tests/") or path.name.startswith("test_"):
            continue
        source = path.read_bytes()
        records = parse_source(source, relative)
        if records:
            lines = source.decode("utf-8", errors="replace").splitlines()
            files.append(SourceFile(relative, lines, records))
    return files


def labeled_prompts(repo: str, root: Path, sample: int = 40, seed: int = 0) -> list[LabeledPrompt]:
    """Labeled prompts for every view: one whole-file prompt per module, and the
    entity-based views for every entity (or a fixed random sample of ``sample`` entities)."""
    files = load_sources(root)
    prompts = []
    for file in files:
        text = f"Contents of {file.path}:\n{file.numbered(1, len(file.lines))}"
        prompts.append(
            LabeledPrompt(repo, "whole-file", text, file.truth(range(1, len(file.lines) + 1)))
        )
    entities = [(f, r) for f in files for r in f.records]
    if len(entities) > sample:
        entities = sorted(random.Random(seed).sample(entities, sample), key=lambda e: e[1].id)
    for file, record in entities:
        for view, text, shown in _entity_views(file, record):
            truth = frozenset() if view == "mention" else file.truth(shown)
            prompts.append(LabeledPrompt(repo, view, text, truth))
    return prompts


def _entity_views(
    file: SourceFile, r: EntityRecord
) -> Iterable[tuple[str, str, range | list[int]]]:
    first, last = r.start_line, r.end_line
    span = range(first, last + 1)
    yield "entity", f"Contents of {file.path}:\n{file.numbered(first, last)}", span
    for percent in (30, 70):
        end = first + math.ceil((last - first + 1) * percent / 100) - 1
        yield (
            f"partial-{percent}",
            f"{file.path}:\n{file.numbered(first, end)}",
            range(first, end + 1),
        )

    block = textwrap.dedent("\n".join(file.lines[first - 1 : last]))
    arrowed = "\n".join(f"{n}→{line}" for n, line in zip(span, block.splitlines(), strict=False))
    yield "reformatted", f"Here is `{r.qualname}`:\n```python\n{arrowed}\n```", span

    edited = _middle_line(file, r)
    after = list(file.lines)
    after[edited - 1] += "  # edited"
    diff = "\n".join(
        difflib.unified_diff(
            file.lines, after, f"a/{file.path}", f"b/{file.path}", n=3, lineterm=""
        )
    )
    yield (
        "diff",
        f"git diff:\n{diff}",
        range(max(1, edited - 3), min(len(file.lines), edited + 3) + 1),
    )

    grep_last = min(len(file.lines), first + GREP_CONTEXT)
    grep = "\n".join(
        f"{file.path}{':' if n == first else '-'}{n}{':' if n == first else '-'}{file.lines[n - 1]}"
        for n in range(first, grep_last + 1)
    )
    yield (
        "grep",
        f"$ grep -n -A {GREP_CONTEXT} 'def {r.qualname.rsplit('.', 1)[-1]}'\n{grep}",
        range(first, grep_last + 1),
    )

    name = r.qualname
    yield (
        "mention",
        f"Next, update the callers of `{name}` in {file.path} "
        f"and make sure `{name}` still handles empty input.",
        [],
    )


def _middle_line(file: SourceFile, r: EntityRecord) -> int:
    own = file.own_lines()[r.id] or [r.start_line]
    return own[len(own) // 2]


def score_prompts(
    prompts: Iterable[LabeledPrompt],
    roots: dict[str, Path],
    settings: PerceptionSettings | None = None,
) -> dict[tuple[str, str], Score]:
    """(repo, view) -> score, matching each prompt against an index of its repo."""
    settings = settings or PerceptionSettings()
    matchers = {
        repo: LineMatcher(
            FingerprintIndex.from_repo(root, settings.min_line_length),
            settings.min_hits,
            settings.min_coverage,
        )
        for repo, root in roots.items()
    }
    scores: dict[tuple[str, str], Score] = {}
    for prompt in prompts:
        predicted = {m.entity.id for m in matchers[prompt.repo].match(prompt.text)}
        scores.setdefault((prompt.repo, prompt.view), Score()).add(predicted, set(prompt.truth))
    return scores


def score_recorded_sessions(
    sessions_dir: Path, settings: PerceptionSettings | None = None
) -> Score:
    """Score recorded sessions with hand-checked context sets (``expected.json``)."""
    settings = settings or PerceptionSettings()
    score = Score()
    for expected_file in sorted(sessions_dir.glob("*/expected.json")):
        expected = json.loads(expected_file.read_text())
        root = (expected_file.parent / expected["repo"]).resolve()
        index = FingerprintIndex.from_repo(root, settings.min_line_length)
        matcher = LineMatcher(index, settings.min_hits, settings.min_coverage)
        results = context_sets(read_calls(expected_file.parent / "log.jsonl"), matcher)
        for result, truth in zip(results, expected["calls"], strict=True):
            score.add(set(result.entity_ids), set(truth))
    return score
