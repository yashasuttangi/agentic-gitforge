/** Where an issue is on its way to a pull request, and what to do next (no DOM; unit-tested). */

import type { IssueRow, IssueView } from "./api";

export type StepState = "done" | "active" | "pending" | "failed";

export interface Step {
  key: "describe" | "plan" | "approve" | "run" | "pr";
  label: string;
  state: StepState;
  hint: string; // what this step means right now
}

export function issueSteps(view: IssueView): Step[] {
  const { issue, plan, evidence, job } = view;
  const running = job !== null;
  const ready = evidence?.ready;
  const steps: Step[] = [
    { key: "describe", label: "Describe", state: "done", hint: issue.url ? "From GitHub" : "Local issue" },
    plan
      ? { key: "plan", label: "Plan", state: "done", hint: `${plan.criteria.length} criteria, ${plan.tasks.length} tasks` }
      : { key: "plan", label: "Plan", state: "active", hint: running ? "The planner is drafting" : "Draft criteria and tasks" },
    !plan
      ? { key: "approve", label: "Approve", state: "pending", hint: "Review the plan" }
      : plan.approved
        ? { key: "approve", label: "Approve", state: "done", hint: `By ${plan.approved_by ?? "you"}` }
        : { key: "approve", label: "Approve", state: "active", hint: plan.status === "approved" ? "Changed: approve again" : "Review, edit, approve" },
    evidence
      ? { key: "run", label: "Run", state: ready === false ? "failed" : "done", hint: ready === false ? "Needs work" : "Evidence ready" }
      : plan?.approved
        ? { key: "run", label: "Run", state: "active", hint: running ? "Agents are working" : "Run the agents" }
        : { key: "run", label: "Run", state: "pending", hint: "Agents, QA, evidence" },
    issue.pr
      ? { key: "pr", label: "Pull request", state: "done", hint: "Opened" }
      : evidence && ready !== false
        ? { key: "pr", label: "Pull request", state: "active", hint: "Review and open" }
        : { key: "pr", label: "Pull request", state: "pending", hint: "From the evidence" },
  ];
  return steps;
}

/** One phrase for the issues list: what the issue is waiting for. */
export function rowStatus(row: IssueRow): { text: string; state: StepState } {
  if (row.pr) return { text: "Pull request open", state: "done" };
  if (row.evidence) return { text: "Ready for a pull request", state: "active" };
  if (row.plan === "approved") return { text: "Ready to run", state: "active" };
  if (row.plan === "draft") return { text: "Awaiting approval", state: "active" };
  return { text: "Needs a plan", state: "pending" };
}

/** The compact version for the issues list: plan, approval, evidence, pull request. */
export function rowSteps(row: IssueRow): { label: string; state: StepState }[] {
  return [
    { label: "Plan", state: row.plan ? "done" : "pending" },
    { label: "Approved", state: row.plan === "approved" ? "done" : row.plan === "draft" ? "active" : "pending" },
    { label: "Evidence", state: row.evidence ? "done" : row.plan === "approved" ? "active" : "pending" },
    { label: "Pull request", state: row.pr ? "done" : row.evidence ? "active" : "pending" },
  ];
}
