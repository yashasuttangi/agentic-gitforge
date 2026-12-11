// KPI groups, merge queue and activity feed. Updated in place so changes animate.

import { animate } from "motion";

import { agentColor } from "./board";
import { flash, h, reducedMotion, setText, syncList, toggle } from "./dom";
import { clockTime, formatCost, formatTokens, shortName } from "./format";
import { icon, type IconName } from "./icons";
import type { DashboardState, FeedItem, Merge, Part } from "./state";

export { formatCost, formatTokens } from "./format";

const FEED_SHOWN = 80;

// --- KPIs: four groups (agents, model usage, coordination, merges) ---------------------

interface Metric {
  key: string;
  label: string;
  value: number;
  format?: (value: number) => string;
  tone?: string; // colours the number when non-zero
  sub?: string; // a live note under the label ("2 held now")
}

/** One slice of a group's bar: an agent, a submission, a share of tokens. */
interface Segment {
  key: string;
  weight: number;
  cls: string;
  color?: string;
  title: string;
}

interface Group {
  key: string;
  label: string;
  icon: IconName;
  metrics: Metric[];
  bar: Segment[];
  live?: { text: string; tone: string }; // a pill in the group's header
}

const int = (v: number): string => String(Math.round(v));
const shown = new WeakMap<Element, number>(); // number each metric currently displays

export function kpiGroups(state: DashboardState): Group[] {
  const c = state.counters;
  const agents = [...state.agents.values()];
  const phases = state.phaseCounts();
  const merges = [...state.merges.values()];
  const open = state.openMerges();
  const held = [...state.links.values()].filter((l) => l.claim).length;
  const waiting = phases.waiting;
  const failed = phases.failed + phases.incomplete;

  const agentLive = agents.length === 0 ? undefined
    : state.finished ? { text: failed ? `${failed} failed` : "All done", tone: failed ? "bad" : "good" }
    : waiting ? { text: `${waiting} waiting`, tone: "warn" }
    : { text: `${phases.working + phases.merging} active`, tone: "info" };
  const agentGroup: Group = {
    key: "agents", label: "Agents", icon: "bot",
    metrics: [
      { key: "working", label: "Working", value: phases.working, tone: "info" },
      { key: "waiting", label: "Waiting", value: phases.waiting, tone: "warn" },
      { key: "merging", label: "Merging", value: phases.merging, tone: "merge" },
      { key: "done", label: "Done", value: phases.done, tone: "good" },
      ...(failed ? [{ key: "failed", label: "Failed", value: failed, tone: "bad" }] : []),
    ],
    bar: agents.map((a) => {
      const phase = state.phase(a);
      return { key: a.id, weight: 1, cls: `phase-${phase}`, color: agentColor(a), title: `${a.id}: ${phase}` };
    }),
  };
  if (agentLive) agentGroup.live = agentLive;

  const usage: Group = {
    key: "usage", label: "Model usage", icon: "cpu",
    metrics: [
      { key: "calls", label: "Calls", value: c.calls },
      { key: "tokens", label: "Tokens", value: c.tokens, format: formatTokens },
      { key: "cost", label: "Cost", value: c.cost, format: (v) => formatCost(v, c.unpriced) },
    ],
    bar: agents.filter((a) => a.tokens > 0).map((a) => ({
      key: a.id, weight: a.tokens, cls: "share", color: agentColor(a),
      title: `${a.id}: ${formatTokens(a.tokens)} tokens (${Math.round((a.tokens / Math.max(c.tokens, 1)) * 100)}%)`,
    })),
  };

  const coordination: Group = {
    key: "coordination", label: "Coordination", icon: "lock",
    metrics: [
      { key: "claims", label: "Claims", value: c.claims, ...(held ? { sub: `${held} held now` } : {}) },
      { key: "waits", label: "Waits", value: c.waits, tone: "warn", ...(waiting ? { sub: `${waiting} waiting now` } : {}) },
      { key: "notices", label: "Notices", value: c.notices, tone: "warn" },
      { key: "decisions", label: "Decisions", value: c.decisions },
    ],
    bar: [],
  };
  if (waiting) coordination.live = { text: `${waiting} blocked`, tone: "warn" };

  const mergeGroup: Group = {
    key: "merges", label: "Merges", icon: "merge",
    metrics: [
      { key: "submitted", label: "Submitted", value: merges.length },
      { key: "merged", label: "Landed", value: c.accepted, tone: "good" },
      { key: "rejected", label: "Rejected", value: c.rejected, tone: "bad" },
    ],
    bar: merges.map((m, i) => ({
      key: m.id, weight: 1, cls: `merge-${m.status === "accepted" ? "landed" : m.status === "rejected" ? "rejected" : open[0] === m ? "active" : "queued"}`,
      color: agentColor(state.agents.get(m.agent)), title: `#${i + 1} ${m.agent}: ${m.message} (${m.status})`,
    })),
  };
  if (open.length) mergeGroup.live = { text: `${open.length} in queue`, tone: "info" };

  return [agentGroup, usage, coordination, mergeGroup];
}

export function renderCounters(root: HTMLElement, state: DashboardState): void {
  syncList(root, kpiGroups(state), (g) => g.key,
    (g) => h("section", { class: `kpi-group kpi-${g.key}`, "aria-label": g.label },
      h("header", { class: "kpi-head" }, icon(g.icon, 14), h("span", { class: "kpi-title" }, g.label), h("span", { class: "kpi-live" })),
      h("div", { class: "kpi-metrics" }),
      h("div", { class: "kpi-bar" })),
    (node, g) => {
      const live = node.querySelector<HTMLElement>(".kpi-live")!;
      live.hidden = !g.live;
      if (g.live) {
        live.className = `kpi-live tone-${g.live.tone}`;
        setText(live, g.live.text);
      }
      syncList(node.querySelector(".kpi-metrics")!, g.metrics, (m) => m.key,
        (m) => h("div", { class: "kpi" }, h("strong", {}, (m.format ?? int)(0)), h("span", { class: "kpi-label" }, m.label), h("span", { class: "kpi-sub" })),
        (cell, m) => updateMetric(cell, m));
      const bar = node.querySelector<HTMLElement>(".kpi-bar")!;
      toggle(bar, "vacant", g.bar.length === 0);
      syncList(bar, g.bar, (s) => s.key,
        () => h("span", { class: "seg" }),
        (seg, s) => {
          seg.className = `seg ${s.cls}`;
          (seg as HTMLElement).style.flexGrow = String(s.weight);
          if (s.color) (seg as HTMLElement).style.setProperty("--agent", s.color);
          seg.setAttribute("title", s.title);
        });
    });
}

function updateMetric(cell: Element, m: Metric): void {
  const format = m.format ?? int;
  cell.className = `kpi${m.value > 0 ? " nonzero" : ""}${m.tone ? ` tone-${m.tone}` : ""}`;
  const sub = cell.querySelector(".kpi-sub")!;
  setText(sub, m.sub ?? "");
  const strong = cell.querySelector("strong")!;
  const from = shown.get(cell) ?? 0;
  if (from === m.value) {
    setText(strong, format(m.value));
    return;
  }
  shown.set(cell, m.value);
  if (reducedMotion()) {
    setText(strong, format(m.value));
    return;
  }
  flash(cell, "bump");
  animate(from, m.value, { duration: 0.6, ease: "easeOut", onUpdate: (v) => setText(strong, format(v)) });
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
