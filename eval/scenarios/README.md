# Scripted scenarios

Scenarios use scripted agents and a fake model upstream, so they need no API key and cost $0.

## Evaluation scenarios

Directories with a `scenario.yaml` are run by `gitforge eval run` under every configuration
(`none`, `weave`, `weave+perception`, `all`). Each one seeds one collision. Its `acceptance/`
tests run on the final target branch to check that every agent's intent survived; agents
never see them. Method: [ADR 0011](../../docs/decisions/0011-evaluation.md). Latest results:
[eval/results/results.md](../results/results.md).

```bash
uv sync --extra eval              # matplotlib, for the plots
uv run gitforge eval list
uv run gitforge eval run          # everything; writes eval/results/
uv run gitforge eval run -s stale-signature -c none -c all --no-matching
```

| Scenario | Repo | Collision |
| --- | --- | --- |
| `stale-signature` | sample shop | dev-2 claims and renames a parameter dev-1's new code passes by keyword |
| `stale-behavior` | sample shop | dev-2 changes what `apply_discount` expects; dev-1 read the old version |
| `same-entity-claimed` | sample shop | both change the same lines of `calculate_tax`, claiming first |
| `same-file-additions` | sample shop | both add a function at the end of the same file |
| `hidden-dependency` | sample shop | dev-1 changes `round_money`, which dev-2 relies on without seeing it |
| `same-entity-unclaimed` | sample shop | both change the same line of `calculate_price`, without claims |
| `independent` | sample shop | control: no collision |
| `mi-strict-chunked` | more-itertools | dev-2 makes `chunked` strict by default; dev-1 relies on the old default |
| `mi-adjacent-additions` | more-itertools | both add a function after `chunked` and list it in `__all__` |

The first more-itertools run clones v11.2.1 into `eval/.cache/` (needs network once).

## Showcase scenarios

The other directories are single-run demonstrations of one mechanism each. They target a git
copy of the sample shop next to this project (`repo: ../../../../shop`):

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
| `claim-wait` | A refused claim waited for: the claim passes on once the holder's change lands. |
| `deadlock-coordinator` | A deadlock between two waiting agents, settled by the coordinator. |

`gitforge demo` (see the top-level README) combines these into one paced showcase.
