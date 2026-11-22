# 0013: UI verification: before/after screenshots, SSIM diffs, evidence branch

**Context.** Phase 8 checks changes users can see. Tests rarely cover what a page looks
like, so QA should compare the app before and after an issue's work, judge the screenshots
against the acceptance criteria, and the pull request should show them.

**Decision.**
- **How to run the app** is project configuration: `ui:` in `.gitforge/project.yaml` gives
  the start command (with a `{port}` placeholder; the port is picked free), the URL, a
  readiness path, default pages and the viewport. The app runs from clean exports of two
  commits: the merge base of the target and issue branches ("before") and the issue
  branch tip ("after"). It never runs in an agent's worktree.
- **Capture and diff.** Playwright (headless Chromium) takes full-page screenshots of the
  same pages in both. scikit-image computes SSIM; pixels whose local dissimilarity exceeds
  0.1 count as changed and are highlighted in red on the "after" image. Pages of different
  sizes are padded with white. Playwright, scikit-image and Pillow are the optional `ui`
  extra.
- **The QA agent judges.** The `qa` role gets a `capture_screenshots` MCP tool (default
  pages, or any paths it chooses). It returns SSIM and the changed share per page, and
  copies the images into the agent's own workspace, so Claude Code can read them without
  extra permissions. The QA prompt (`{ui}` placeholder) tells it to look before judging
  criteria about what users see. Verdicts still go through `report_criteria`, so there are
  no separate model API calls. If QA never captures, GitForge captures the default pages
  anyway; the evidence then marks them "not reviewed by QA".
- **Evidence and PRs.** Screenshots are stored in `.gitforge/issues/<id>/screenshots/`, and the
  evidence report shows a before / after / diff table per page. A failed capture is
  reported and keeps the report from being ready. `gitforge issue pr --open` commits the
  images to the orphan branch `gitforge/evidence` (as `<issue id>/<file>.png`), using a
  temporary index so the checkout is untouched. It pushes that branch and embeds the
  images in the PR body by URL, pinned to the evidence commit
  (`/blob/<commit>/<path>?raw=true`).

**Alternatives.** Committing images to the issue branch (they would be merged into the
code). Keeping images local (reviewers would not see them). Asking the Claude API directly
for a visual verdict (needs a key and a separate spending path; the QA agent can already
read images). A pixel-count diff with Pillow (lighter, but noisy on anti-aliasing and
shifted layouts; SSIM is what the plan named).

**Consequences.** Projects with a UI need the `ui` extra and `playwright install chromium`;
CI installs both. Image URLs on the evidence branch show for anyone who can read the
repository. The evidence branch only grows. Dynamic pages (clocks, random data) produce
diffs that QA has to interpret. Real Claude Code reading the screenshots has not been
tried yet.
