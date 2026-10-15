# 0005: Staleness notices go at the end of the last user message, once

**Context.** Notices must reach the agent's model without breaking the agent or its prompt
cache. The proxy adds them, so they never enter the agent's own message history.

**Decision.**
- The adapter appends the notice as a text block to the **last user message**, after any tool
  results. Earlier content is untouched, so the cached prompt prefix stays valid.
- Per call the order is: perceive the request, update the staleness engine, take notices,
  inject. The call that first contains stale code already carries the notice.
- Each (agent, entity, new version) is delivered **once** (DEVELOPMENT.md §6). The model's
  reply stays in the agent's history and carries its reaction forward.
- Before delivery, each queued notice is checked again. If the entity left the agent's context
  or the cause was reverted, the notice is dropped and a `NoticeDropped` event is logged.
- Notices are wrapped in `<gitforge-notice>` tags. The log records the request as the agent
  sent it, and stores the injected text separately in `injected`, so replay stays exact.

**Alternatives.** The system prompt, which invalidates the whole prompt cache on every
injection. Re-injecting on every call, which makes notices pile up.

**Consequences.** If the model ignores a notice, it is not repeated. Re-injection is a
possible tuning knob if evaluation (phase 6) shows notices getting lost.
