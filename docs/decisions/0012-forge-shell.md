# 0012: Forge shell: projects, issues with approved plans, roles, evidence PRs

**Context.** Phase 7 wraps the engine in a forge: start from a GitHub repo and its issues,
turn an issue into acceptance criteria a human approves, split it into tasks for agents in
roles, and hand back a pull request that shows the work was verified. Two steps reach
outside the machine (reading GitHub, opening a PR), and drafting criteria needs a model.

**Decision.**
- **Projects.** `gitforge project add <url>` clones into `~/.gitforge/projects/<name>`
  (`GITFORGE_HOME` overrides the location). A local path is registered in place. The
  registry is `~/.gitforge/projects.yaml`. Each project's settings live in
  `<repo>/.gitforge/project.yaml`: the run-file keys without `agents`, plus `github:
  owner/repo` (by default taken from the origin remote). `project add` writes defaults: Weave
  if installed, else plain git.
- **Issues.** Issues are files in `<repo>/.gitforge/issues/<id>/` (front matter plus
  body), local (`local-<n>`, `gitforge issue new`) or imported from GitHub (`gh-<n>`,
  `gitforge issue pull`, via the `gh` CLI, which handles authentication). The same
  directory holds the plan, the evidence and the PR body.
- **Plans need a human.** `gitforge issue plan` runs a *planner* agent, an ordinary agent
  run through the proxy. It submits criteria and tasks with the `submit_plan` MCP tool, and
  they are saved as a draft `plan.yaml`. The human edits it and runs `gitforge issue
  approve`, which stamps the approver (git `user.name`), the time, and a hash of the
  criteria and tasks. `gitforge issue run` refuses drafts and plans edited after approval.
  Tasks may set a launcher (`agent: {preset|command|script, model}`) to pick the agent for
  that task.
- **Roles.** Built-in `dev`, `qa`, `resolver` and `planner` are YAML in
  `src/gitforge/agents/roles/`. `<repo>/.gitforge/roles/*.yaml` add roles or override
  them. A role sets the agent's GitForge tools, its appended system prompt, its task
  prompt template and its default launcher. The MCP endpoint offers each agent only its
  role's tools. Leftover work is auto-submitted only for roles that submit work.
- **Runs.** Work lands on `gitforge/issue/<id>`, never on the target branch. One `dev` agent
  per task runs in parallel through the whole engine (perception, claims, merge queue,
  resolver), with the issue branch as the run's target. Then a `qa` agent reports a
  verdict and evidence per criterion (`report_criteria`). Then the tests run on the branch
  tip. Tasks and verdicts are stored in the database (migration 5).
- **Evidence and PRs.** `evidence.md` (plus `.json`) shows who approved the criteria, each
  criterion's QA verdict and evidence, merges per task with rejection reasons, the final
  test run, and coordination counts. It says "Ready for review" only when every criterion
  passes, every task landed work, and the tests pass. `gitforge issue pr` writes `pr.md`
  and prints the commands. Only `--open` pushes the branch and runs `gh pr create`.

**Alternatives.** Calling the Claude API directly to draft plans (the planner as an agent
reuses the proxy, perception and any CLI agent). Approving in the dashboard (the CLI and a
reviewable file come first; the desktop UI is phase 9). Opening PRs automatically
(publishing is outward-facing, so it needs an explicit flag). Using the GitHub REST API
with tokens (`gh` already handles authentication and enterprise hosts).

**Consequences.** The whole flow is tested end to end with scripted agents, a fake model and
a fake `gh`, but not yet with real Claude Code or real GitHub. Issue state is local to the
clone (`.gitforge/` is not tracked). QA verdicts are only as good as the QA agent. Phase 8
adds screenshots and visual checks to the same evidence report.
