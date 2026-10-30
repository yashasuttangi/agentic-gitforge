# Recorded sessions (replay tests)

Each sub-directory is one agent session plus a hand-checked context set per call.
`tests/replay/test_sessions.py` replays perception over every session found here.

```
<session-name>/
├── log.jsonl       # copied from .gitforge/logs/<agent_id>/<session>.jsonl
└── expected.json   # {"description": ..., "repo": <path relative to this dir>, "calls": [[entity ids], ...]}
```

`calls[i]` is the sorted list of entity ids the i-th call (with a request body) should contain.

## Adding a real session

1. Run `gitforge proxy`, point an agent at `http://127.0.0.1:8787/agents/<id>`, and work on a git copy of `src/gitforge/demo/sample_repo` (or run `gitforge demo`).
2. Copy the log here as `log.jsonl`.
3. Generate a draft with `gitforge inspect log.jsonl --repo <that copy> --json`,
   then **check every call by hand** against the prompts and fix `expected.json`.

Set `repo` in `expected.json` to the code the session saw. Entities are indexed from its
*current* files, so a session stays valid only while that code is unchanged (commit-pinned
indexing is not built yet).

`synthetic-tax-fix/` is a generated example of the format, not a real recording.
