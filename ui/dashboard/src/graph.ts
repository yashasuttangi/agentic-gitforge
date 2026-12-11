// The merge queue as a git graph, newest at the top like `git log --graph`.
//
// The target branch is the trunk on the left. Every agent gets a lane in its colour that forks
// from the trunk at the run's base commit. Each submission is a node on its agent's lane: a
// landed one curves back into the trunk at a merge commit, the one being merged pulses with a
// dashed line toward the trunk, a rejected one ends in a red cross. Agents still developing
// show a live node at the top of their lane (a clock while they wait for a claim).
//
// Rows are HTML (text wraps, details expand); the SVG behind them is redrawn from the rows'
// measured positions after every render and resize.

import { agentColor } from "./board";
import { h, setText, syncList } from "./dom";
import { shortName } from "./format";
import { icon, type IconName } from "./icons";
import type { DashboardState, Merge, Phase } from "./state";

const SVG = "http://www.w3.org/2000/svg";
const TRUNK_X = 12;
const LANE_GAP = 16;
const NODE_Y = 17; // node centre below a row's top: the middle of its first line
const MAX_LANES = 6; // more agents share lanes (by start order)

export type GraphRow =
  | { kind: "head"; key: "head" }
  | { kind: "work"; key: string; agent: string; phase: Phase }
  | { kind: "merge"; key: string; merge: Merge; place: number } // place: 0 merging now, n in line, -1 finished
  | { kind: "base"; key: "base" };

export interface GraphModel {
  rows: GraphRow[];
  lanes: string[]; // agent ids, lane 1.. in order
}

/** Rows top to bottom (head, agents still developing, submissions newest first, base). */
export function graphModel(state: DashboardState): GraphModel {
  const agents = [...state.agents.values()].sort((a, b) => a.color - b.color);
  if (agents.length === 0) return { rows: [], lanes: [] };
  const open = state.openMerges();
  const work: GraphRow[] = [];
  for (const agent of agents) {
    const phase = state.phase(agent);
    const live = phase === "working" || phase === "waiting";
    const failed = (phase === "failed" || phase === "incomplete") && agent.landed === 0;
    if (live || failed) work.push({ kind: "work", key: `work:${agent.id}`, agent: agent.id, phase });
  }
  const merges: GraphRow[] = [...state.merges.values()].reverse().map((merge) => ({
    kind: "merge", key: merge.id, merge, place: open.indexOf(merge),
  }));
  const used = new Set([...work, ...merges].map((r) => (r.kind === "work" ? r.agent : r.kind === "merge" ? r.merge.agent : "")));
  const lanes = agents.map((a) => a.id).filter((id) => used.has(id));
  return { rows: [{ kind: "head", key: "head" }, ...work, ...merges, { kind: "base", key: "base" }], lanes };
}

interface Shape {
  key: string;
  tag: "path" | "circle" | "g";
  cls: string;
  color?: string;
  attrs: Record<string, string>;
  children?: Shape[];
}

export class MergeGraphView {
  private readonly svg: SVGSVGElement;
  private readonly list: HTMLOListElement;
  private model: GraphModel = { rows: [], lanes: [] };
  private state: DashboardState | undefined;
  private queued = false;

  constructor(private readonly root: HTMLElement) {
    this.svg = document.createElementNS(SVG, "svg");
    this.svg.classList.add("graph-lines");
    this.svg.setAttribute("aria-hidden", "true");
    this.list = h("ol", { class: "graph-rows" });
    root.append(this.svg, this.list);
    new ResizeObserver(() => this.queueDraw()).observe(this.list);
  }

  render(state: DashboardState, countEl: HTMLElement): void {
    this.state = state;
    this.model = graphModel(state);
    const open = state.openMerges().length;
    setText(countEl, state.merges.size ? (open ? `${open} in queue` : String(state.merges.size)) : "");
    if (this.model.rows.length === 0) {
      if (!this.list.querySelector(".empty")) {
        this.list.replaceChildren(h("li", { class: "empty", "data-key": "empty" }, icon("merge", 18), "No branches yet"));
      }
      this.svg.replaceChildren();
      return;
    }
    const lanes = Math.min(this.model.lanes.length, MAX_LANES);
    this.root.style.setProperty("--gutter", `${laneX(lanes) + 14}px`);
    syncList(this.list, this.model.rows, (r) => r.key, (r) => createRow(r), (node, r) => updateRow(node, r, state));
    this.queueDraw();
  }

  private queueDraw(): void {
    if (this.queued) return;
    this.queued = true;
    requestAnimationFrame(() => {
      this.queued = false;
      this.draw();
    });
  }

  private draw(): void {
    const state = this.state;
    const rows = this.model.rows;
    if (!state || rows.length === 0) return;
    const y = new Map<string, number>();
    for (const node of Array.from(this.list.children) as HTMLElement[]) {
      const key = node.getAttribute("data-key");
      if (key) y.set(key, node.offsetTop + NODE_Y);
    }
    const yHead = y.get("head");
    const yBase = y.get("base");
    if (yHead === undefined || yBase === undefined) return;
    this.svg.setAttribute("width", String(laneX(MAX_LANES) + 14));
    this.svg.setAttribute("height", String(this.list.offsetHeight));

    const lane = (agent: string): number => laneX((this.model.lanes.indexOf(agent) % MAX_LANES) + 1);
    const color = (agent: string): string => agentColor(state.agents.get(agent));
    const shapes: Shape[] = [];
    const trunk = TRUNK_X;
    shapes.push({ key: "trunk", tag: "path", cls: "trunk", attrs: { d: `M ${trunk} ${yHead} L ${trunk} ${yBase}` } });

    // Lanes: fork at the base, run up to the agent's newest row.
    for (const agent of this.model.lanes) {
      const x = lane(agent);
      const top = Math.min(...rows.filter((r) => rowAgent(r) === agent).map((r) => y.get(r.key) ?? yBase));
      const fork = yBase - 20;
      const d = `M ${trunk} ${yBase} C ${trunk} ${yBase - 12}, ${x} ${yBase - 9}, ${x} ${fork} L ${x} ${Math.min(top, fork)}`;
      shapes.push({ key: `lane:${agent}`, tag: "path", cls: "lane", color: color(agent), attrs: { d } });
    }

    for (const row of rows) {
      const ry = y.get(row.key);
      if (ry === undefined) continue;
      if (row.kind === "head") shapes.push(dot("head", "node head", trunk, ry, 5.5));
      else if (row.kind === "base") shapes.push(dot("base", "node base", trunk, ry, 4.5));
      else if (row.kind === "work") shapes.push(...workShapes(row, lane(row.agent), ry, color(row.agent)));
      else shapes.push(...mergeShapes(row, lane(row.merge.agent), trunk, ry, color(row.merge.agent)));
    }
    syncShapes(this.svg, shapes);
  }
}

const laneX = (index: number): number => TRUNK_X + LANE_GAP * index;

function rowAgent(row: GraphRow): string | undefined {
  return row.kind === "work" ? row.agent : row.kind === "merge" ? row.merge.agent : undefined;
}

function dot(key: string, cls: string, x: number, y: number, r: number, color?: string): Shape {
  const shape: Shape = { key, tag: "circle", cls, attrs: { cx: String(x), cy: String(y), r: String(r) } };
  if (color) shape.color = color;
  return shape;
}

function cross(key: string, x: number, y: number): Shape {
  const s = 2.6;
  return { key, tag: "path", cls: "xmark", attrs: { d: `M ${x - s} ${y - s} L ${x + s} ${y + s} M ${x + s} ${y - s} L ${x - s} ${y + s}` } };
}

function workShapes(row: Extract<GraphRow, { kind: "work" }>, x: number, y: number, color: string): Shape[] {
  const k = row.key;
  if (row.phase === "waiting") {
    // A clock face whose hand sweeps; the transparent disc makes the group's box the face, so
    // the hand turns about the centre.
    return [
      dot(`${k}:face`, "node clock", x, y, 6.5),
      { key: `${k}:hand`, tag: "g", cls: "clock-hand", attrs: {}, children: [
        dot(`${k}:hand-box`, "clock-box", x, y, 6.5),
        { key: `${k}:hand-line`, tag: "path", cls: "clock-line", attrs: { d: `M ${x} ${y} L ${x} ${y - 4.2}` } },
      ] },
    ];
  }
  if (row.phase === "working") {
    return [dot(`${k}:ping`, "ping", x, y, 5, color), dot(`${k}:node`, "node working", x, y, 5, color)];
  }
  return [dot(`${k}:node`, "node rejected", x, y, 5.5), cross(`${k}:x`, x, y)];
}

function mergeShapes(row: Extract<GraphRow, { kind: "merge" }>, x: number, trunk: number, y: number, color: string): Shape[] {
  const k = row.key;
  const m = row.merge;
  const join = y - 14;
  const curve = `M ${x} ${y} C ${x} ${y - 9}, ${trunk} ${y - 6}, ${trunk} ${join}`;
  if (m.status === "accepted") {
    return [
      { key: `${k}:in`, tag: "path", cls: "merge-in", color, attrs: { d: curve } },
      dot(`${k}:node`, "node landed", x, y, 5, color),
      dot(`${k}:commit`, "node commit", trunk, join, 4.5),
    ];
  }
  if (m.status === "rejected") return [dot(`${k}:node`, "node rejected", x, y, 5.5), cross(`${k}:x`, x, y)];
  const active = row.place === 0;
  const tone = m.status === "conflict" && m.resolved === undefined ? "conflict" : active ? "active" : "queued";
  const shapes: Shape[] = [{ key: `${k}:try`, tag: "path", cls: `merge-try${active ? " active" : ""}`, color, attrs: { d: curve } }];
  if (active) shapes.push(dot(`${k}:ping`, `ping ${tone}`, x, y, 5, color));
  shapes.push(dot(`${k}:node`, `node ${tone}`, x, y, 5, color));
  return shapes;
}

function syncShapes(parent: Element, shapes: Shape[]): void {
  syncList(parent, shapes, (s) => s.key,
    (s) => {
      const node = document.createElementNS(SVG, s.tag);
      node.setAttribute("class", s.cls);
      return node;
    },
    (node, s) => {
      if (node.getAttribute("class") !== s.cls) node.setAttribute("class", s.cls);
      for (const [name, value] of Object.entries(s.attrs)) if (node.getAttribute(name) !== value) node.setAttribute(name, value);
      if (s.color) (node as SVGElement).style.setProperty("--agent", s.color);
      if (s.children) syncShapes(node, s.children);
    });
}

// --- rows ------------------------------------------------------------------------

function createRow(row: GraphRow): Element {
  switch (row.kind) {
    case "head":
      return h("li", { class: "graph-row head" },
        h("div", { class: "row-line" }, h("span", { class: "trunk-label" }, icon("branch", 12), h("span", { class: "branch" })),
          h("code", { class: "row-commit" }), h("span", { class: "row-meta" })));
    case "base":
      return h("li", { class: "graph-row base" }, h("div", { class: "row-line" }, h("span", { class: "row-meta" })));
    default:
      return h("li", { class: `graph-row ${row.kind}` },
        h("div", { class: "row-line" }, h("span", { class: "agent-chip" }), h("span", { class: "row-title" })),
        h("div", { class: "row-status" }, h("span", { class: "row-icon" }), h("span", { class: "row-text" })),
        h("div", { class: "merge-notes" }));
  }
}

function updateRow(node: Element, row: GraphRow, state: DashboardState): void {
  const target = state.run?.target_branch ?? "main";
  if (row.kind === "head") {
    setText(node.querySelector(".branch")!, target);
    const head = state.head ?? state.run?.base_commit ?? "";
    setText(node.querySelector(".row-commit")!, head.slice(0, 8));
    const landed = [...state.merges.values()].filter((m) => m.status === "accepted").length;
    setText(node.querySelector(".row-meta")!, landed ? `${landed} landed` : "nothing landed yet");
    return;
  }
  if (row.kind === "base") {
    const base = state.run?.base_commit.slice(0, 8) ?? "";
    setText(node.querySelector(".row-meta")!, `Agents branched from ${target} @ ${base}`);
    return;
  }
  const agentId = row.kind === "work" ? row.agent : row.merge.agent;
  const chip = node.querySelector<HTMLElement>(".agent-chip")!;
  setText(chip, agentId);
  chip.style.setProperty("--agent", agentColor(state.agents.get(agentId)));

  const status = row.kind === "work" ? workStatus(row, state) : mergeStatus(row, target);
  node.className = `graph-row ${row.kind} tone-${status.tone}`;
  if (row.kind === "merge" && row.merge.status === "accepted" && node.getAttribute("data-landed") !== "1") {
    if (node.getAttribute("data-landed") === "0") node.classList.add("just-landed");
    node.setAttribute("data-landed", "1");
  } else if (row.kind === "merge" && row.merge.status !== "accepted") {
    node.setAttribute("data-landed", "0");
  }
  const title = node.querySelector(".row-title")!;
  setText(title, status.title);
  title.setAttribute("title", status.title);
  const iconEl = node.querySelector(".row-icon")!;
  if (iconEl.getAttribute("data-icon") !== status.icon) {
    iconEl.setAttribute("data-icon", status.icon);
    iconEl.replaceChildren(icon(status.icon, 13));
  }
  setText(node.querySelector(".row-text")!, status.text);
  setText(node.querySelector(".merge-notes")!, status.notes);
  if (row.kind === "merge" && row.merge.details && !node.querySelector("details")) {
    node.append(h("details", {}, h("summary", {}, "Test output"), h("pre", {}, row.merge.details)));
  }
}

interface RowStatus { title: string; icon: IconName; text: string; tone: string; notes: string }

function workStatus(row: Extract<GraphRow, { kind: "work" }>, state: DashboardState): RowStatus {
  const agent = state.agents.get(row.agent);
  if (row.phase === "waiting" && agent?.waitingFor) {
    const by = state.blockers(row.agent);
    return {
      title: "Developing on its branch", icon: "hourglass", tone: "waiting", notes: "",
      text: `Waiting for ${shortName(agent.waitingFor)}${by.length ? ` (held by ${by.join(", ")})` : ""}`,
    };
  }
  if (row.phase === "working") {
    const held = state.held(row.agent).map(shortName);
    return {
      title: "Developing on its branch", icon: "spinner", tone: "working", notes: "",
      text: held.length ? `Working · holds ${held.join(", ")}` : "Working · nothing submitted yet",
    };
  }
  return {
    title: "Landed no work", icon: "x", tone: "rejected", notes: "",
    text: agent?.incompleteReason ?? (agent?.returncode ? `Exited with code ${agent.returncode}` : "Finished without a merge"),
  };
}

function mergeStatus(row: Extract<GraphRow, { kind: "merge" }>, target: string): RowStatus {
  const m = row.merge;
  const notes: string[] = [];
  if (m.conflictEntities.length) notes.push(`conflict in ${m.conflictEntities.map(shortName).join(", ")}`);
  if (m.resolved !== undefined) notes.push(m.resolved ? "resolver fixed it" : "resolver failed");
  if (m.testMs !== undefined) notes.push(`tests ${(m.testMs / 1000).toFixed(1)}s`);
  const base = { title: m.message, notes: notes.join(" · ") };
  if (m.status === "accepted") {
    return { ...base, icon: "merge", tone: "landed", text: `Landed on ${target}${m.commit ? ` as ${m.commit.slice(0, 8)}` : ""}` };
  }
  if (m.status === "rejected") {
    const why = m.reason ?? "rejected";
    return { ...base, icon: "x", tone: "rejected", text: `Rejected: ${why}` };
  }
  if (m.status === "conflict" && m.resolved === undefined) {
    return { ...base, icon: "alert", tone: "conflict", text: "Merge conflict · the resolver is on it" };
  }
  if (row.place === 0) {
    const text = m.testsPassed ? `Tests passed · landing on ${target}` : `Merging into ${target} · running tests`;
    return { ...base, icon: "spinner", tone: "active", text };
  }
  return { ...base, icon: "hourglass", tone: "queued", text: `Queued · ${row.place} ahead of it` };
}
