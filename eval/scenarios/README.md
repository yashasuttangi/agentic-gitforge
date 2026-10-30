# Scripted scenarios

Each scenario is a run file plus one script per agent. They use scripted agents and a fake model
upstream, so they need no API key. All of them target a git copy of the sample shop next to this
project (`repo: ../../../../shop`):

```bash
cp -r src/gitforge/demo/sample_repo ../shop
(cd ../shop && git init -b main && git add . && git commit -m "initial")
uv run gitforge init --repo ../shop      # Weave merge driver; needed by scenarios that merge

uv run gitforge run eval/scenarios/<name>/run.yaml --open
```

| Scenario | Shows |
| --- | --- |
| `two-agent-collision` | A *pending* notice: dev-2 edits code that dev-1 has in context. |
| `predicted-claim` | A *predicted* warning: dev-2's claim reaches dev-1 before the write. |
| `broken-merge` | A merge rejected by the tests, the failure sent back, the fix landed. |
| `conflict-resolver` | A same-entity conflict resolved by the resolver agent. |

`gitforge demo` (see the top-level README) combines these into one paced showcase.
