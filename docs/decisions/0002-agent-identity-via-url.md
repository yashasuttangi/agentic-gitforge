# 0002: Agents are identified by a URL path prefix on the proxy

**Context.** Every model call must be attributed to an agent. Most agent CLIs let you set an
API base URL but not arbitrary request headers.

**Decision.** Each agent gets its own base URL: `http://127.0.0.1:8787/agents/<agent_id>`.
The proxy strips the prefix before forwarding. Requests without a prefix are logged as
`default`. Agent ids are restricted to `[A-Za-z0-9_-]{1,64}` because they become directory names.

**Alternatives.** A custom header (not settable in most CLIs); one proxy port per agent
(more processes and port management); inferring identity from API keys (fragile).

**Consequences.** The phase 2 agent runner only needs to set the base-URL env var per agent.
Logs land in `.gitforge/logs/<agent_id>/<session>.jsonl`.
