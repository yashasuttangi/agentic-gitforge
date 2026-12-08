"""Proxy hook that perceives each model call and injects stale-context notices.

Order per call: compute the context set -> update the staleness engine -> take this
agent's notices -> render them into the outgoing request. So the very call that first
contains stale code already carries the notice.

With ``inject=False`` (``layers.notices: false``) notices are detected and recorded but never
delivered, which measures what an agent would have missed. Coordinator instructions waiting
in the ``mailbox`` are delivered in the same block either way.
"""

import logging
from pathlib import Path

from gitforge.coordination.mailbox import Mailbox, render_messages
from gitforge.entities.versions import VersionStore
from gitforge.events.bus import EventBus
from gitforge.events.models import CoordinatorMessageDelivered, ModelCallLogged, ModelCallPerceived
from gitforge.perception.service import PerceptionService
from gitforge.proxy.calllog import CallRecord
from gitforge.proxy.pricing import call_cost
from gitforge.proxy.providers.base import JSON, ProviderAdapter
from gitforge.staleness.engine import StalenessEngine
from gitforge.staleness.notices import render_notices

log = logging.getLogger(__name__)


class StalenessHook:
    def __init__(
        self,
        adapter: ProviderAdapter,
        perception: PerceptionService,
        engine: StalenessEngine,
        versions: VersionStore,
        bus: EventBus,
        agent_ids: set[str],
        inject: bool = True,
        mailbox: Mailbox | None = None,
    ) -> None:
        self._adapter = adapter
        self._perception = perception
        self._engine = engine
        self._versions = versions
        self._bus = bus
        self._agent_ids = agent_ids
        self._inject = inject
        self._mailbox = mailbox

    def before_forward(self, agent_id: str, call_id: str, request: JSON) -> str | None:
        if agent_id not in self._agent_ids:
            log.warning("model call from unknown agent %r: forwarded without perception", agent_id)
            return None
        context = self._perception.context(agent_id, self._adapter.prompt_text(request))
        self._engine.update_context(agent_id, context)
        notices = self._engine.take_notices(agent_id, call_id) if self._inject else []
        stale = self._engine.uninformed_stale(agent_id)
        self._bus.publish(
            ModelCallPerceived(agent_id=agent_id, call_id=call_id, context=context, stale=stale)
        )
        blocks = [render_notices(notices, self._versions)] if notices else []
        messages = self._mailbox.take(agent_id) if self._mailbox is not None else []
        if messages:
            blocks.append(render_messages(messages))
            for case_id in dict.fromkeys(m.case_id for m in messages):
                self._bus.publish(
                    CoordinatorMessageDelivered(agent_id=agent_id, call_id=call_id, case_id=case_id)
                )
        return "\n\n".join(blocks) or None

    def after_call(self, record: CallRecord, log_path: Path | None) -> None:
        usage = record.usage
        model = str((record.request or {}).get("model") or "")
        self._bus.publish(
            ModelCallLogged(
                agent_id=record.agent_id,
                call_id=record.id,
                log_path=str(log_path) if log_path else "",
                status_code=record.status_code,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_write_tokens=usage.cache_creation_input_tokens,
                cache_read_tokens=usage.cache_read_input_tokens,
                model=model,
                cost_usd=call_cost(model, usage),
            )
        )
