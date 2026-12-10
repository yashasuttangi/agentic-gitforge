// Stats, merge queue and activity feed. Updated in place so new items animate in.

import { animate } from "motion";

import { agentColor } from "./board";
import { h, reducedMotion, setText, syncList, toggle } from "./dom";
import { clockTime, formatCost, formatTokens, shortName } from "./format";
import { icon, type IconName } from "./icons";
import type { DashboardState, FeedItem, Merge, Part } from "./state";

export { formatCost, formatTokens } from "./format";

const FEED_SHOWN = 80;

interface Stat {
  key: string;
  label: string;
  icon: IconName;
  value: number;
  format: (value: number) => string;
  tone?: string;
}

const shown = new WeakMap<Element, number>(); // number each stat currently displays

export function renderCounters(root: HTMLElement, state: DashboardState): void {
  const c = state.counters;
  const int = (v: number): string => String(Math.round(v));
  const stats: Stat[] = [
    { key: "calls", label: "Model calls", icon: "messages", value: c.calls, format: int },
    { key: "tokens", label: "Tokens", icon: "cpu", value: c.tokens, format: formatTokens },
    { key: "cost", label: "Cost", icon: "coins", value: c.cost, format: (v) => formatCost(v, c.unpriced) },
    { key: "notices", label: "Notices", icon: "bell", value: c.notices, format: int, tone: "warn" },
    { key: "claims", label: "Claims", icon: "lock", value: c.claims, format: int },
    { key: "waits", label: "Waits", icon: "hourglass", value: c.waits, format: int },
    { key: "decisions", label: "Decisions", icon: "gavel", value: c.decisions, format: int },
    { key: "merged", label: "Merged", icon: "merge", value: c.accepted, format: int, tone: "good" },
    { key: "rejected", label: "Rejected", icon: "x", value: c.rejected, format: int, tone: "bad" },
  ];
  syncList(root, stats, (s) => s.key,
    (s) => h("div", { class: `stat${s.tone ? ` tone-${s.tone}` : ""}` },
      h("span", { class: "stat-icon" }, icon(s.icon, 16)),
      h("div", { class: "stat-body" }, h("strong", {}, s.format(0)), h("span", {}, s.label))),
    (node, s) => {
      const strong = node.querySelector("strong")!;
      toggle(node, "nonzero", s.value > 0);
      const from = shown.get(node) ?? 0;
      if (from === s.value) {
        setText(strong, s.format(s.value));
        return;
      }
      shown.set(node, s.value);
      if (reducedMotion()) {
        setText(strong, s.format(s.value));
        return;
      }
      animate(from, s.value, { duration: 0.6, ease: "easeOut", onUpdate: (v) => setText(strong, s.format(v)) });
    });
}

// --- merge queue ----------------------------------------------------------------

type StepState = "done" | "active" | "failed" | "pending";

export function renderMerges(root: HTMLElement, countEl: HTMLElement, state: DashboardState): void {
  const merges = [...state.merges.values()].reverse();
  setText(countEl, merges.length ? String(merges.length) : "");
  if (merges.length === 0) {
    if (!root.querySelector(".empty")) {
      root.replaceChildren(h("li", { class: "empty", "data-key": "empty" }, icon("merge", 18), "No submissions yet"));
    }
    return;
  }
  syncList(root, merges, (m) => m.id, () => createMerge(), (node, m) => updateMerge(node, m, state));
}

function createMerge(): Element {
  return h("li", { class: "merge" },
    h("div", { class: "merge-head" }, h("span", { class: "agent-chip" }), h("span", { class: "message" })),
    h("ol", { class: "steps" }),
    h("div", { class: "merge-notes" }));
}

function updateMerge(node: Element, merge: Merge, state: DashboardState): void {
  const wasAccepted = node.classList.contains("accepted");
  node.className = `merge ${merge.status}`;
  if (merge.status === "accepted" && !wasAccepted && node.isConnected) node.classList.add("just-landed");
  const chip = node.querySelector<HTMLElement>(".agent-chip")!;
  setText(chip, merge.agent);
  chip.style.setProperty("--agent", agentColor(state.agents.get(merge.agent)));
  const message = node.querySelector(".message")!;
  setText(message, merge.message);
  message.setAttribute("title", merge.message);

  const steps: { key: string; label: string; state: StepState; icon: IconName }[] = [
    { key: "queued", label: "Queued", state: "done", icon: "send" },
    { key: "test", label: mergeStepLabel(merge), state: testStep(merge), icon: "test" },
    { key: "land", label: "Landed", state: landStep(merge), icon: "merge" },
  ];
  syncList(node.querySelector(".steps")!, steps, (s) => s.key,
    () => h("li", {}, h("span", { class: "step-dot" }), h("span", { class: "step-label" })),
    (step, s) => {
      step.className = `step ${s.state}`;
      const dot = step.querySelector(".step-dot")!;
      if (dot.getAttribute("data-state") !== s.state) {
        dot.setAttribute("data-state", s.state);
        const name: IconName = s.state === "done" ? "check" : s.state === "failed" ? "x" : s.state === "active" ? "spinner" : s.icon;
        dot.replaceChildren(icon(name, 14));
      }
      setText(step.querySelector(".step-label")!, s.label);
    });

  const notes: string[] = [];
  if (merge.conflictEntities.length) notes.push(`conflict in ${merge.conflictEntities.map(shortName).join(", ")}`);
  if (merge.resolved !== undefined) notes.push(merge.resolved ? "resolver fixed it" : "resolver failed");
  if (merge.testMs !== undefined) notes.push(`tests ${(merge.testMs / 1000).toFixed(1)}s`);
  if (merge.reason && merge.status === "rejected" && merge.reason !== "tests failed") notes.push(merge.reason);
  if (merge.commit) notes.push(merge.commit.slice(0, 8));
  setText(node.querySelector(".merge-notes")!, notes.join(" · "));

  const hasDetails = node.querySelector("details");
  if (merge.details && !hasDetails) {
    node.append(h("details", {}, h("summary", {}, "Test output"), h("pre", {}, merge.details)));
  }
}

function mergeStepLabel(merge: Merge): string {
  if (merge.status === "conflict" && merge.resolved === undefined) return "Resolving";
  return "Tested";
}

function testStep(merge: Merge): StepState {
  if (merge.testsPassed === true) return "done";
  if (merge.testsPassed === false) return "failed";
  if (merge.status === "rejected") return "failed";
  return "active";
}

function landStep(merge: Merge): StepState {
  if (merge.status === "accepted") return "done";
  return merge.status === "rejected" ? "failed" : "pending";
}

// --- activity feed ----------------------------------------------------------------

export function renderFeed(root: HTMLElement, state: DashboardState): void {
  const items = state.feed.slice(-FEED_SHOWN).reverse();
  if (items.length === 0) {
    if (!root.querySelector(".empty")) {
      root.replaceChildren(h("li", { class: "empty", "data-key": "empty" }, icon("dot", 18), "Nothing has happened yet"));
    }
    return;
  }
  syncList(root, items, (item) => String(item.seq), (item) => createFeedItem(item, state), () => undefined);
}

function createFeedItem(item: FeedItem, state: DashboardState): Element {
  return h("li", { class: `feed-item tone-${item.tone}` },
    h("span", { class: "feed-icon" }, icon(item.icon, 14)),
    h("p", { class: "feed-text" }, ...item.parts.map((part) => renderPart(part, state))),
    h("time", { datetime: item.ts }, clockTime(item.ts)));
}

function renderPart(part: Part, state: DashboardState): Node {
  if (typeof part === "string") return document.createTextNode(part);
  if ("agent" in part) {
    const chip = h("span", { class: "agent-chip" }, part.agent);
    chip.style.setProperty("--agent", agentColor(state.agents.get(part.agent)));
    return chip;
  }
  if ("entity" in part) return h("code", { class: "entity-chip", title: part.entity }, shortName(part.entity));
  return h("code", { class: "code-chip" }, part.code);
}
