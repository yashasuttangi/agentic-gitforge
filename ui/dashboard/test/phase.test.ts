import assert from "node:assert/strict";
import { test } from "node:test";

import { DashboardState } from "../src/state";

const PRICE = "shop/pricing.py::calculate_price";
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

test("a waiting agent is blocked by the holder of its claim, and the holder knows it", () => {
  const state = twoAgents();
  apply(state, "ClaimAcquired", { agent_id: "dev-2", entity_id: PRICE });
  apply(state, "ClaimWaiting", { agent_id: "dev-1", entity_id: PRICE, holders: ["dev-2"], position: 1 });
  const dev1 = state.agents.get("dev-1")!;
  assert.equal(state.phase(dev1), "waiting");
  assert.deepEqual(state.blockers("dev-1"), ["dev-2"]);
  assert.deepEqual(state.blocking("dev-2"), ["dev-1"]);
  assert.deepEqual(state.held("dev-2"), [PRICE]);

  apply(state, "ClaimWaitEnded", { agent_id: "dev-1", entity_id: PRICE, outcome: "granted", waited_ms: 1200 });
  assert.equal(state.phase(dev1), "working");
  assert.deepEqual(state.blocking("dev-2"), []);
});

test("an agent is merging until its work lands, even after it exits, and only then done", () => {
  const state = twoAgents();
  apply(state, "WorkSubmitted", { submission_id: "s1", agent_id: "dev-1", commit: "c1", message: "Fix" });
  apply(state, "AgentExited", { agent_id: "dev-1", returncode: 0 });
  const dev1 = state.agents.get("dev-1")!;
  assert.equal(state.phase(dev1), "merging");
  apply(state, "MergeAccepted", { submission_id: "s1", agent_id: "dev-1", commit: "abc12345", target_branch: "main" });
  assert.equal(state.phase(dev1), "done");
  apply(state, "AgentExited", { agent_id: "dev-2", returncode: 1 });
  assert.equal(state.phase(state.agents.get("dev-2")!), "failed");
});
