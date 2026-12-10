import assert from "node:assert/strict";
import { test } from "node:test";

import { formatCost, formatTokens } from "../src/format";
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

test("waits draw an edge until the claim is handed over", () => {
  const state = fold(
    ["ClaimAcquired", { agent_id: "dev-2", entity_id: PRICE }],
    ["ClaimWaiting", { agent_id: "dev-1", entity_id: PRICE, holders: ["dev-2"], position: 1 }],
  );
  assert.equal(state.link("dev-1", PRICE).waiting, true);
  state.apply(event("ClaimReleaseDeferred", { agent_id: "dev-2", entity_id: PRICE, waiting: ["dev-1"] }));
  state.apply(event("ClaimWaitEnded", { agent_id: "dev-1", entity_id: PRICE, outcome: "granted", waited_ms: 2500 }));
  assert.equal(state.links.has(linkKey("dev-1", PRICE)), false);
  assert.equal(state.counters.waits, 1);
  assert.match(state.feed.at(-1)?.text ?? "", /dev-1 got calculate_price after 2\.5s/);
});

test("deadlocks, coordinator decisions and incomplete agents are reported", () => {
  const state = fold(
    ["AgentStarted", { agent_id: "dev-1", role: "dev", branch: "b" }],
    ["DeadlockDetected", { agent_id: "dev-2", entity_id: PRICE, cycle: ["dev-2", "dev-1"] }],
    ["CoordinationStarted", { case_id: "case-1", agents: ["dev-1", "dev-2"], requests: ["r1"] }],
    ["CoordinationDecided", {
      case_id: "case-1", decided_by: "coordinator", summary: "dev-1 goes first",
      messages: {}, releases: [], grants: [],
    }],
    ["AgentIncomplete", { agent_id: "dev-1", reason: "it ended without submitting any work" }],
  );
  const texts = state.feed.map((item) => item.text);
  assert.ok(texts.includes("deadlock: dev-2 → dev-1 → dev-2 over calculate_price"));
  assert.ok(texts.includes("case-1 decided: dev-1 goes first"));
  assert.equal(state.counters.decisions, 1);
  assert.equal(state.agents.get("dev-1")?.status, "incomplete");
});

test("model calls add up tokens and cost", () => {
  const state = fold(
    ["ModelCallLogged", {
      agent_id: "dev-1", call_id: "c1", model: "claude-haiku-5-5", input_tokens: 2,
      output_tokens: 140, cache_write_tokens: 1969, cache_read_tokens: 23403, cost_usd: 0.0005,
    }],
    ["ModelCallLogged", {
      agent_id: "dev-2", call_id: "c2", model: "scripted", input_tokens: 10, output_tokens: 5,
      cost_usd: null,
    }],
  );
  assert.equal(state.counters.tokens, 2 + 140 + 1969 + 23403 + 15);
  assert.equal(state.counters.cost, 0.0005);
  assert.equal(state.counters.unpriced, 1);
});

test("token and cost formatting", () => {
  assert.equal(formatTokens(559195), "559k");
  assert.equal(formatTokens(1234567), "1.2M");
  assert.equal(formatCost(0.0156, 0), "$0.0156");
  assert.equal(formatCost(12.5, 2), "$12.50+");
  assert.equal(formatCost(0, 3), "n/a");
});

test("cases, agent activity and the finished run", () => {
  const state = fold(
    ["AgentStarted", { agent_id: "dev-1", role: "dev", branch: "b" }],
    ["ClaimWaiting", { agent_id: "dev-1", entity_id: PRICE, holders: ["dev-2"], position: 1 }],
    ["CoordinationStarted", { case_id: "case-1", agents: ["dev-1", "dev-2"], requests: ["r1"] }],
  );
  assert.equal(state.agents.get("dev-1")?.waitingFor, PRICE);
  assert.equal(state.counters.waits, 1); // counted while the wait lasts
  assert.equal(state.cases.get("case-1")?.status, "deciding");
  assert.equal(state.finished, false);

  state.apply(event("CoordinationDecided", {
    case_id: "case-1", decided_by: "coordinator", summary: "dev-1 first", messages: {}, releases: [], grants: [],
  }));
  state.apply(event("ClaimWaitEnded", { agent_id: "dev-1", entity_id: PRICE, outcome: "granted", waited_ms: 10 }));
  state.apply(event("WorkSubmitted", { submission_id: "s1", agent_id: "dev-1", commit: "c", message: "m" }));
  assert.equal(state.pendingMerge("dev-1")?.id, "s1");
  state.apply(event("MergeAccepted", { submission_id: "s1", agent_id: "dev-1", commit: "abcdef12", target_branch: "main" }));
  state.apply(event("AgentExited", { agent_id: "dev-1", returncode: 0 }));
  assert.equal(state.cases.get("case-1")?.summary, "dev-1 first");
  assert.equal(state.agents.get("dev-1")?.waitingFor, undefined);
  assert.equal(state.agents.get("dev-1")?.landed, 1);
  assert.equal(state.finished, true);
  const landed = state.feed.find((item) => item.icon === "merge");
  assert.equal(landed?.text, "dev-1 landed work on main (abcdef12)");
  assert.deepEqual(landed?.parts[0], { agent: "dev-1" });
});

test("names, kinds and run labels", async () => {
  const { entityKind, fileOf, isTestFile, runDate } = await import("../src/format");
  assert.equal(entityKind("shop/cart.py::Cart.add_item"), "method");
  assert.equal(entityKind("shop/cart.py::Cart"), "class");
  assert.equal(entityKind("tests/test_cart.py::test_total"), "test");
  assert.equal(entityKind("shop/pricing.py::round_money"), "function");
  assert.equal(fileOf(PRICE), "shop/pricing.py");
  assert.ok(isTestFile("tests/test_pricing.py") && !isTestFile("shop/pricing.py"));
  assert.equal(runDate("20261210-015411")?.toISOString(), "2026-12-10T01:54:11.000Z");
  assert.equal(runDate("e2e"), undefined);
});
