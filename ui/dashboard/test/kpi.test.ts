import assert from "node:assert/strict";
import { test } from "node:test";

import { kpiGroups } from "../src/panels";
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

test("KPIs come in four groups, and the agent group counts phases", () => {
  const state = twoAgents();
  apply(state, "ClaimAcquired", { agent_id: "dev-2", entity_id: PRICE });
  apply(state, "ClaimWaiting", { agent_id: "dev-1", entity_id: PRICE, holders: ["dev-2"], position: 1 });
  const groups = kpiGroups(state);
  assert.deepEqual(groups.map((g) => g.key), ["agents", "usage", "coordination", "merges"]);
  const agents = groups[0]!;
  const value = (key: string): number | undefined => agents.metrics.find((m) => m.key === key)?.value;
  assert.equal(value("working"), 1);
  assert.equal(value("waiting"), 1);
  assert.deepEqual(agents.live, { text: "1 waiting", tone: "warn" });
  const claims = groups[2]!.metrics.find((m) => m.key === "claims")!;
  assert.equal(claims.sub, "1 held now");
});
