"""Replay perception over a recorded call log: which entities did each call contain?

This needs no model access, so it can be re-run whenever matching rules change.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from gitforge.perception.matcher import EntityMatch, LineMatcher
from gitforge.proxy.calllog import CallRecord
from gitforge.proxy.providers import get_adapter


@dataclass(frozen=True)
class CallContext:
    call: CallRecord
    matches: list[EntityMatch]  # the call's context set, sorted by entity id

    @property
    def entity_ids(self) -> list[str]:
        return [m.entity.id for m in self.matches]


def context_sets(calls: Iterable[CallRecord], matcher: LineMatcher) -> list[CallContext]:
    """Context set of every call that has a request body, in log order."""
    results = []
    for call in calls:
        if call.request is None:
            continue
        prompt = get_adapter(call.provider).prompt_text(call.request)
        results.append(CallContext(call=call, matches=matcher.match(prompt)))
    return results
