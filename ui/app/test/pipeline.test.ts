import assert from "node:assert/strict";
import { test } from "node:test";

import type { IssueView, PlanView } from "../src/api";
import { issueSteps, rowStatus, rowSteps } from "../src/pipeline";

const PLAN: PlanView = {
  text: "", status: "draft", approved: false, approved_by: null, approved_at: null,
  criteria: [{ id: "AC1", text: "x" }], tasks: [{ id: "T1", title: "t", role: "dev", intent: "i", criteria: ["AC1"] }],
};

function view(extra: Partial<IssueView>): IssueView {
  return {
    issue: { id: "local-1", title: "T", body: "", source: "local", url: null, labels: [], pr: null, branch: "b" },
    plan: null, evidence: null, pr_preview: null, job: null, ...extra,
  };
}

const states = (v: IssueView): string => issueSteps(v).map((s) => s.state[0]).join("");

test("the pipeline follows an issue from plan to pull request", () => {
  assert.equal(states(view({})), "dappp"); // done, active (plan), pending...
  assert.equal(states(view({ plan: PLAN })), "ddapp");
  const approved = { ...PLAN, status: "approved", approved: true, approved_by: "me" };
  assert.equal(states(view({ plan: approved })), "dddap");
  assert.equal(states(view({ plan: approved, evidence: { markdown: "", ready: true } })), "dddda");
  assert.equal(states(view({ plan: approved, evidence: { markdown: "", ready: false } })), "dddfp");
  const done = view({ plan: approved, evidence: { markdown: "", ready: true } });
  done.issue.pr = "https://github.com/o/r/pull/1";
  assert.equal(states(done), "ddddd");
  assert.equal(issueSteps(view({ plan: { ...PLAN, status: "approved" } }))[2]?.hint, "Changed: approve again");
});

test("issue rows show plan, approval, evidence and pull request", () => {
  const row = { id: "gh-1", title: "t", source: "github", url: null, plan: "approved" as const, evidence: false, pr: null };
  assert.deepEqual(rowSteps(row).map((s) => s.state), ["done", "done", "active", "pending"]);
  assert.deepEqual(rowSteps({ ...row, plan: null }).map((s) => s.state), ["pending", "pending", "pending", "pending"]);
  assert.equal(rowStatus(row).text, "Ready to run");
  assert.equal(rowStatus({ ...row, plan: "draft" }).text, "Awaiting approval");
  assert.equal(rowStatus({ ...row, evidence: true, pr: "u" }).text, "Pull request open");
});
