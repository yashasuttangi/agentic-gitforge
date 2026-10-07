# 0001: Anthropic Messages is the first proxy API format

**Context.** Phase 1 builds the proxy for one API format first. Aider and mini-swe-agent can
both target Claude models through a custom base URL.

**Decision.** The first provider adapter handles the Anthropic Messages API (`POST /v1/messages`),
including SSE streaming. Adapters live in `proxy/providers/` behind the `ProviderAdapter` protocol.

**Alternatives.** OpenAI Chat Completions (broadest support, incl. OpenRouter / local models).

**Consequences.** Adding OpenAI later means one new adapter module plus a registry entry; the
SSE parser (`providers/sse.py`), call log, and perception code are format-agnostic.
