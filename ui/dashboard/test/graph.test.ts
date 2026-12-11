import assert from "node:assert/strict";
import { test } from "node:test";

import { graphModel } from "../src/graph";
import { DashboardState } from "../src/state";

let nextId = 0;

function apply(state: DashboardState, type: string, payload: Record<string, unknown>): DashboardState {
  nextId += 1;
  state.apply({ id: nextId, type, ts: "2026-12-10T12:00:00+00:00", payload });
  return state;
}

function twoAgents(): DashboardState {
  const state = new DashboardState();
  apply(state, "AgentStarted", { agent_id: "dev-1", role: "dev", branch: "b1" });
  apply(state, "AgentStarted", { agent_id: "dev-2", role: "dev", branch: "b2" });
  return state;
}

test("the graph puts developing agents above submissions, newest first, between head and base", () => {
  const state = twoAgents();
  apply(state, "WorkSubmitted", { submission_id: "s1", agent_id: "dev-1", commit: "c1", message: "First" });
  apply(state, "WorkSubmitted", { submission_id: "s2", agent_id: "dev-1", commit: "c2", message: "Second" });
  const model = graphModel(state);
  assert.deepEqual(model.rows.map((r) => r.key), ["head", "work:dev-2", "s2", "s1", "base"]);
  assert.deepEqual(model.lanes, ["dev-1", "dev-2"]);
  const places = model.rows.flatMap((r) => (r.kind === "merge" ? [r.place] : []));
  assert.deepEqual(places, [1, 0]); // s1 merges first; s2 has one ahead of it

  apply(state, "MergeAccepted", { submission_id: "s1", agent_id: "dev-1", commit: "abc12345", target_branch: "main" });
  apply(state, "MergeRejected", { submission_id: "s2", agent_id: "dev-1", reason: "tests failed", details: "" });
  const after = graphModel(state).rows.flatMap((r) => (r.kind === "merge" ? [r.place] : []));
  assert.deepEqual(after, [-1, -1]);
});

test("no agents, no graph", () => {
  assert.deepEqual(graphModel(new DashboardState()).rows, []);
});
