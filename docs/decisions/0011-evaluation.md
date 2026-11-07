# 0011: Evaluation with scripted collisions, layer switches and labeled prompts

**Context.** Phase 6 has to show, with numbers anyone can reproduce, what each layer adds:
conflicts caught per stage, broken merges, wasted agent work, tokens and cost, and how
accurately perception matches. Real agents are non-deterministic and cost money, and the
plan's spending cap is not set yet.

**Decision.**
- **Scripted agents, reactive.** Scenarios (`eval/scenarios/*/scenario.yaml`) use scripted
  agents and the fake upstream, so a run is $0 and reproduces exactly. The fake upstream
  repeats the title of every GitForge notice it is sent, as a model reading its prompt would.
  Scripts branch on what the agent was told (`if: {notice: ...}`, `{claim: rejected}`,
  `{submit: REJECTED}`) and can `sync` the target branch or `resolve` conflict markers.
- **Layer switches.** Run files gained `layers: {claims, notices, gate}`. Perception always
  runs: with `notices: false`, staleness is still detected and recorded, and each model call
  records which code in its context had changed without the agent being told. With
  `gate: false`, tests still run and are recorded, and the merge lands anyway.
- **Four configurations** (`gitforge.eval.configs`): `none` (plain git merges), `weave`
  (Weave merges and claims), `weave+perception` (plus notices and claim warnings), and
  `all` (plus the test gate and the resolver agent).
- **Classification.** Each scenario seeds one collision. A run is classified by the *first*
  stage that surfaced it: predicted (claim refused or claim warning), detected
  (pending/confirmed notice), merge conflict, tests, or none of them. In the last case the run
  is *clean* if the final target branch is correct and *escaped* if not. Correct means the
  repo's tests and the scenario's hidden acceptance tests pass, so every agent's intent
  survived. Wasted work is *rework* (rejected submissions) plus *stale calls*.
- **Real repo.** more-itertools 11.2.1 (MIT), cloned once at the pinned tag into
  `eval/.cache/` and copied into a fresh git repo per run.
- **Matching accuracy.** Prompts are generated from each repo's source in the shapes agents
  see code: whole files, single entities, truncated reads, reformatted snippets, diffs, grep
  output and plain mentions. Labels follow from construction: an entity is seen when at
  least half of its own non-blank lines are shown. The hand-checked recorded sessions in
  `tests/fixtures/sessions/` are scored the same way.
- **Outputs.** `gitforge eval run` writes `results.json`, `results.md` and SVG plots
  (matplotlib, optional `eval` extra) with no timestamps, so committed results diff cleanly.

**Alternatives.** Real Claude Code runs (cost, variance, and they need the spending cap
first). Static scripts that ignore notices, under which every configuration would behave the
same. Hand-labeling generated prompts (slow, and no more accurate than labels by
construction). Vendoring the real repo (bulk; a pinned clone is reproducible).

**Consequences.** The results show what the layers *surface* and what an agent that acts on
it would avoid. They do not show how often a real model acts on a notice. That needs
real-agent runs, which this harness can host later (an agent with `preset` instead of
`script`). Scripts encode each scenario's ideal reaction, so a scenario is evidence for a
mechanism, not a frequency. Weave configurations are skipped where Weave is not installed.
