// Side panels: run counters, merge queue, activity feed. Plain DOM, rebuilt from state.

import type { DashboardState, Merge } from "./state";

const STATUS_LABEL: Record<Merge["status"], string> = {
  queued: "queued",
  conflict: "conflict",
  testing: "testing",
  accepted: "accepted",
  rejected: "rejected",
};

export function renderCounters(root: HTMLElement, state: DashboardState): void {
  const { calls, notices, claims, waits, decisions, accepted, rejected } = state.counters;
  const items: [string, string][] = [
    ["model calls", String(calls)],
    ["tokens", formatTokens(state.counters.tokens)],
    ["cost", formatCost(state.counters.cost, state.counters.unpriced)],
    ["notices", String(notices)],
    ["claims", String(claims)],
    ["waits", String(waits)],
    ["decisions", String(decisions)],
    ["merged", String(accepted)],
    ["rejected", String(rejected)],
  ];
  root.replaceChildren(
    ...items.map(([label, value]) =>
      el("div", { class: "counter" }, el("strong", {}, value), el("span", {}, label)),
    ),
  );
}

/** 559195 -> "559k"; 1234567 -> "1.2M". */
export function formatTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}k`;
  return String(tokens);
}

/** Dollars with enough digits for cheap runs; a "+" marks calls to unpriced models. */
export function formatCost(dollars: number, unpriced: number): string {
  const text = dollars < 1 ? `$${dollars.toFixed(4)}` : `$${dollars.toFixed(2)}`;
  return unpriced > 0 ? `${text}+` : text;
}

export function renderMerges(root: HTMLElement, state: DashboardState): void {
  const merges = [...state.merges.values()].reverse();
  if (merges.length === 0) {
    root.replaceChildren(el("p", { class: "empty" }, "No submissions yet."));
    return;
  }
  root.replaceChildren(...merges.map(mergeItem));
}

function mergeItem(merge: Merge): HTMLElement {
  const notes: string[] = [];
  if (merge.conflictEntities.length > 0) notes.push(`conflict: ${merge.conflictEntities.map(short).join(", ")}`);
  if (merge.resolved !== undefined) notes.push(merge.resolved ? "resolver fixed it" : "resolver failed");
  if (merge.testsPassed !== undefined) notes.push(merge.testsPassed ? "tests passed" : "tests failed");
  if (merge.reason && merge.status === "rejected" && merge.reason !== "tests failed") {
    notes.push(merge.reason);
  }
  if (merge.commit) notes.push(merge.commit.slice(0, 8));
  const item = el(
    "li",
    { class: `merge ${merge.status}` },
    el("div", { class: "merge-head" },
      el("span", { class: `pill ${merge.status}` }, STATUS_LABEL[merge.status]),
      el("strong", {}, merge.agent),
      el("span", { class: "message" }, merge.message),
    ),
    el("div", { class: "merge-notes" }, notes.join(" · ")),
  );
  if (merge.details) {
    item.append(el("details", {}, el("summary", {}, "Output"), el("pre", {}, merge.details)));
  }
  return item;
}

export function renderFeed(root: HTMLElement, state: DashboardState): void {
  const items = state.feed.slice(-60).reverse();
  root.replaceChildren(
    ...items.map((item) =>
      el("li", { class: `feed ${item.tone}` },
        el("time", {}, item.ts.slice(11, 19)),
        el("span", {}, item.text),
      ),
    ),
  );
}

function short(entityId: string): string {
  return entityId.split("::")[1] ?? entityId;
}

function el(tag: string, attrs: Record<string, string>, ...children: (Node | string)[]): HTMLElement {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}
