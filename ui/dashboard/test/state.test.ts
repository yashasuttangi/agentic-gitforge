import assert from "node:assert/strict";
import { test } from "node:test";

import { DashboardState, FEED_LIMIT, linkKey } from "../src/state";
import type { LoggedEvent } from "../src/types";

const PRICE = "shop/pricing.py::calculate_price";
let nextId = 0;

function fold(...events: [string, Record<string, unknown>][]): DashboardState {
  const state = new DashboardState();
  for (const [type, payload] of events) state.apply(event(type, payload));
  return state;
}

function event(type: string, payload: Record<string, unknown>): LoggedEvent {
  nextId += 1;
  return { id: nextId, type, ts: "2026-10-25T12:00:00+00:00", payload };
}

test("context links follow the latest call", () => {
  const tax = "shop/pricing.py::calculate_tax";
  const state = fold(
    ["AgentStarted", { agent_id: "dev-1", role: "dev", branch: "b" }],
    ["ModelCallPerceived", { agent_id: "dev-1", call_id: "c1", context: { [PRICE]: "v1", [tax]: "v1" } }],
    ["ModelCallPerceived", { agent_id: "dev-1", call_id: "c2", context: { [PRICE]: "v1" } }],
  );
  assert.equal(state.counters.calls, 2);
  assert.deepEqual([...state.links.keys()], [linkKey("dev-1", PRICE)]);
});

test("claims and staleness color entities amber then red", () => {
  const state = fold(
    ["ModelCallPerceived", { agent_id: "dev-1", call_id: "c1", context: { [PRICE]: "v1" } }],
    ["ClaimAcquired", { agent_id: "dev-2", entity_id: PRICE }],
    ["StalenessDetected", { kind: "predicted", agent_id: "dev-1", entity_id: PRICE, cause_agent_id: "dev-2" }],
  );
  assert.equal(state.link("dev-2", PRICE).claim, true);
  assert.equal(state.entityTone(PRICE), "amber");

  state.apply(event("StalenessDetected", { kind: "pending", agent_id: "dev-1", entity_id: PRICE, cause_agent_id: "dev-2" }));
  assert.equal(state.entityTone(PRICE), "red");
  state.apply(event("StalenessDetected", { kind: "predicted", agent_id: "dev-1", entity_id: PRICE, cause_agent_id: "dev-3" }));
  assert.equal(state.link("dev-1", PRICE).staleness, "pending"); // never downgraded

  state.apply(event("ModelCallPerceived", { agent_id: "dev-1", call_id: "c2", context: {} }));
  assert.equal(state.entityTone(PRICE), "normal"); // out of context: no longer stale for dev-1
});

test("releasing the last relation removes the link", () => {
  const state = fold(
    ["ClaimAcquired", { agent_id: "dev-2", entity_id: PRICE }],
    ["ClaimReleased", { agent_id: "dev-2", entity_id: PRICE }],
  );
  assert.equal(state.links.size, 0);
});

test("merge queue items move through their states", () => {
  const state = fold(
    ["WorkSubmitted", { submission_id: "s1", agent_id: "dev-2", commit: "c", message: "Fee" }],
    ["MergeConflictDetected", { submission_id: "s1", agent_id: "dev-2", entities: [PRICE] }],
  );
  assert.equal(state.merges.get("s1")?.status, "conflict");
  assert.equal(state.entityTone(PRICE), "red");

  state.apply(event("ResolverFinished", { submission_id: "s1", resolved: true }));
  state.apply(event("VerificationFinished", { submission_id: "s1", passed: true, duration_ms: 10 }));
  state.apply(event("MergeAccepted", { submission_id: "s1", agent_id: "dev-2", commit: "abcdef123", target_branch: "main" }));
  const merge = state.merges.get("s1");
  assert.equal(merge?.status, "accepted");
  assert.equal(merge?.resolved, true);
  assert.equal(state.entityTone(PRICE), "normal");
  assert.equal(state.counters.accepted, 1);

  state.apply(event("WorkSubmitted", { submission_id: "s2", agent_id: "dev-2", commit: "d", message: "Again" }));
  state.apply(event("MergeRejected", { submission_id: "s2", agent_id: "dev-2", reason: "tests failed", details: "1 failed" }));
  assert.equal(state.merges.get("s2")?.details, "1 failed");
  assert.equal(state.counters.rejected, 1);
});

test("unknown events are ignored and the feed is bounded", () => {
  const state = fold(["SomethingNew", { x: 1 }]);
  assert.equal(state.feed.length, 0);
  for (let i = 0; i < FEED_LIMIT + 20; i += 1) {
    state.apply(event("ClaimRejected", { agent_id: "a", entity_id: PRICE, holders: ["b"] }));
  }
  assert.equal(state.feed.length, FEED_LIMIT);
  assert.equal(state.lastEventId, nextId);
});
