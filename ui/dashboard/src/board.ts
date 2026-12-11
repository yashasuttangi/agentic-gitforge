// The board: agents on the left, the code they touch on the right, edges for what matters.
//
// Claims are solid edges in the agent's colour and waits are animated dotted edges. Context
// ("this agent has read this code") is shown as coloured dots on each entity row instead of
// edges, and drawn as faint edges only for the agent or entity under the pointer.

import { animate } from "motion";

import { flash, h, reducedMotion, setText, syncList, toggle } from "./dom";
import { entityKind, fileOf, formatCost, formatTokens, isTestFile, shortName } from "./format";
import { icon, type IconName } from "./icons";
import type { Agent, DashboardState, Entity, Link, Phase } from "./state";

const SVG = "http://www.w3.org/2000/svg";
export const AGENT_PALETTE = 8; // --agent-0 .. --agent-7 in style.css

export const agentColor = (agent: Agent | undefined): string =>
  `var(--agent-${(agent?.color ?? 0) % AGENT_PALETTE})`;

interface FileGroup {
  path: string;
  test: boolean;
  entities: Entity[];
  activity: number;
}

interface Edge {
  id: string;
  kind: "claim" | "flow" | "wait" | "context" | "blocked";
  agent: string;
  d: string;
}

type Activity = { name: IconName; text: string; cls: Phase };

/** The avatar's glyph for each phase (waiting gets an animated clock instead). */
const PHASE_ICON: Record<Phase, IconName> = {
  working: "bot", waiting: "hourglass", merging: "merge", done: "check", failed: "x", incomplete: "alert",
};

export class BoardView {
  private readonly agentsEl: HTMLElement;
  private readonly filesEl: HTMLElement;
  private readonly svg: SVGSVGElement;
  private readonly emptyEl: HTMLElement;
  private readonly casesEl: HTMLElement;
  private readonly collapsed = new Map<string, boolean>(); // user's choice per file
  private readonly revisions = new Map<string, string>(); // what each row last showed
  private hoverAgent: string | undefined;
  private hoverEntity: string | undefined;
  private state: DashboardState | undefined;
  private edgesQueued = false;

  constructor(private readonly root: HTMLElement) {
    this.svg = document.createElementNS(SVG, "svg");
    this.svg.classList.add("edges");
    this.agentsEl = h("div", { class: "col agents", role: "list", "aria-label": "Agents" });
    this.filesEl = h("div", { class: "col files", role: "list", "aria-label": "Code" });
    this.emptyEl = h(
      "div",
      { class: "board-empty" },
      icon("workflow", 40),
      h("strong", {}, "Waiting for agents"),
      h("span", {}, "Start a run with "),
      h("code", {}, "gitforge run <run-file> --open"),
    );
    this.casesEl = h("section", { class: "cases-card", hidden: "" },
      h("div", { class: "cases-head" }, h("span", { class: "avatar" }, icon("gavel", 18)),
        h("div", { class: "agent-name" }, h("strong", {}, "Coordinator"), h("span", { class: "role" }, "settles deadlocks"))),
      h("ol", { class: "cases" }));
    const agentsCol = h("div", { class: "col left" }, this.agentsEl, this.casesEl);
    root.append(this.svg, agentsCol, this.filesEl, this.emptyEl);
    new ResizeObserver(() => this.queueEdges()).observe(root);
    root.addEventListener("scroll", () => this.queueEdges(), { passive: true });
  }

  clear(): void {
    this.agentsEl.replaceChildren();
    this.filesEl.replaceChildren();
    this.svg.replaceChildren();
    this.revisions.clear();
  }

  render(state: DashboardState): void {
    this.state = state;
    const agents = [...state.agents.values()];
    toggle(this.root, "is-empty", agents.length === 0);
    syncList(this.agentsEl, agents, (a) => a.id, (a) => this.createAgent(a), (node, a) => this.updateAgent(node, a, state));
    syncList(this.filesEl, groupFiles(state), (f) => f.path, (f) => this.createFile(f), (node, f) => this.updateFile(node, f, state));
    this.renderCases(state);
    this.applyHover(); // updates reset class names
    this.queueEdges();
  }

  // --- agents -------------------------------------------------------------------

  private createAgent(agent: Agent): Element {
    const card = h(
      "article",
      { class: "agent-card", role: "listitem", tabindex: "0" },
      h("div", { class: "agent-head" },
        h("span", { class: "avatar" }, icon("bot", 18)),
        h("div", { class: "agent-name" }, h("strong", {}, agent.id), h("span", { class: "role" })),
        h("span", { class: "agent-state" })),
      h("div", { class: "agent-activity" }),
      h("div", { class: "agent-relations" }),
      h("dl", { class: "agent-stats" }),
      h("span", { class: "agent-progress", "aria-hidden": "true" }),
    );
    card.style.setProperty("--agent", agentColor(agent));
    card.addEventListener("mouseenter", () => this.hover(agent.id, undefined));
    card.addEventListener("mouseleave", () => this.hover(undefined, undefined));
    card.addEventListener("focus", () => this.hover(agent.id, undefined));
    card.addEventListener("blur", () => this.hover(undefined, undefined));
    if (!reducedMotion()) animate(card, { opacity: [0, 1], transform: ["translateX(-8px)", "none"] }, { duration: 0.35 });
    return card;
  }

  private updateAgent(node: Element, agent: Agent, state: DashboardState): void {
    const activity = describeActivity(agent, state);
    const previous = node.getAttribute("data-phase");
    node.className = `agent-card ${activity.cls}`;
    node.setAttribute("data-phase", activity.cls);
    if (previous !== null && previous !== activity.cls) flash(node, "phase-change");
    setText(node.querySelector(".role")!, agent.role);
    const stateEl = node.querySelector(".agent-state")!;
    if (stateEl.getAttribute("data-state") !== activity.cls) {
      stateEl.setAttribute("data-state", activity.cls);
      stateEl.replaceChildren(icon(activity.name, 14), h("span", {}, label(activity.cls)));
      const avatar = node.querySelector(".avatar")!;
      avatar.replaceChildren(activity.cls === "waiting" ? clockFace() : icon(PHASE_ICON[activity.cls], 18));
    }
    const activityEl = node.querySelector(".agent-activity")!;
    setText(activityEl, activity.text);
    activityEl.setAttribute("title", activity.text);

    // Live relations: locks it holds, who blocks it, whom it blocks.
    const relations: { key: string; cls: string; name: IconName; text: string; title: string }[] = [];
    for (const entity of state.held(agent.id)) {
      relations.push({ key: `hold:${entity}`, cls: "hold", name: "lock", text: shortName(entity), title: `Holds the claim on ${entity}` });
    }
    for (const other of state.blockers(agent.id)) {
      relations.push({ key: `by:${other}`, cls: "blocked-by", name: "hourglass", text: `blocked by ${other}`, title: `${other} holds what ${agent.id} waits for` });
    }
    for (const other of state.blocking(agent.id)) {
      relations.push({ key: `on:${other}`, cls: "blocking", name: "lock", text: `${other} waits on it`, title: `${other} is waiting for a claim ${agent.id} holds` });
    }
    const relationsEl = node.querySelector(".agent-relations")!;
    toggle(relationsEl, "vacant", relations.length === 0);
    syncList(relationsEl, relations, (r) => r.key,
      (r) => h("span", { class: `relation ${r.cls}`, title: r.title }, icon(r.name, 11), h("span", {}, r.text)),
      () => undefined);

    const holds = [...state.links.values()].filter((l) => l.agent === agent.id && l.claim).length;
    const stats: [string, string][] = [
      ["calls", String(agent.calls)],
      ["tokens", formatTokens(agent.tokens)],
      ["cost", formatCost(agent.cost, agent.unpriced)],
      ["claims", String(holds)],
    ];
    syncList(node.querySelector(".agent-stats")!, stats, ([k]) => k,
      ([k]) => h("div", {}, h("dt", {}, k), h("dd", {})),
      (cell, [, v]) => setText(cell.querySelector("dd")!, v));
  }

  private renderCases(state: DashboardState): void {
    const cases = [...state.cases.values()].reverse();
    this.casesEl.hidden = cases.length === 0;
    syncList(this.casesEl.querySelector(".cases")!, cases, (c) => c.id,
      () => h("li", { class: "case" }, h("div", { class: "case-head" }, h("code", {}), h("span", { class: "case-state" })), h("p", {})),
      (node, c) => {
        node.className = `case ${c.status}`;
        setText(node.querySelector("code")!, c.id);
        const stateEl = node.querySelector(".case-state")!;
        if (stateEl.getAttribute("data-state") !== c.status) {
          stateEl.setAttribute("data-state", c.status);
          const deciding = c.status === "deciding";
          stateEl.replaceChildren(icon(deciding ? "spinner" : "check", 12), h("span", {}, deciding ? "Deciding" : c.decidedBy === "coordinator" ? "Decided" : "Fallback"));
        }
        setText(node.querySelector("p")!, c.summary ?? `Agents: ${c.agents.join(", ")}`);
      });
  }

  // --- files and entities ----------------------------------------------------------

  private createFile(file: FileGroup): Element {
    const [dir, base] = splitPath(file.path);
    const toggleButton = h("button", { class: "file-head", type: "button", "aria-expanded": "true" },
      icon("chevron", 14, "chevron"),
      icon(file.test ? "test" : "file", 16, "file-icon"),
      h("span", { class: "path" }, h("span", { class: "dir" }, dir), h("span", { class: "base" }, base)),
      h("span", { class: "file-meta" }));
    toggleButton.addEventListener("click", () => {
      const open = toggleButton.getAttribute("aria-expanded") === "true";
      this.collapsed.set(file.path, open);
      if (this.state) this.render(this.state);
    });
    const card = h("section", { class: "file-card", role: "listitem" }, toggleButton, h("ol", { class: "entities" }));
    if (!reducedMotion()) animate(card, { opacity: [0, 1], transform: ["translateY(6px)", "none"] }, { duration: 0.35 });
    return card;
  }

  private updateFile(node: Element, file: FileGroup, state: DashboardState): void {
    const collapsed = this.collapsed.get(file.path) ?? (file.test && file.activity === 0);
    toggle(node, "collapsed", collapsed);
    toggle(node, "active", file.activity > 0);
    node.querySelector(".file-head")!.setAttribute("aria-expanded", String(!collapsed));
    const seen = new Set(file.entities.flatMap((e) => state.linksOf(e.id).filter((l) => l.context).map((l) => l.agent)));
    const noun = file.test ? "test" : "entit";
    const count = file.entities.length;
    setText(node.querySelector(".file-meta")!,
      `${count} ${file.test ? (count === 1 ? noun : `${noun}s`) : count === 1 ? `${noun}y` : `${noun}ies`}` +
      (collapsed && seen.size ? ` · read by ${[...seen].join(", ")}` : ""));
    const list = node.querySelector(".entities")!;
    syncList(list, collapsed ? [] : file.entities, (e) => e.id, (e) => this.createEntity(e), (row, e) => this.updateEntity(row, e, state));
  }

  private createEntity(entity: Entity): Element {
    const kind = entityKind(entity.id);
    const row = h("li", { class: "entity", tabindex: "0" },
      h("span", { class: `kind kind-${kind}` }, icon(kind === "test" ? "test" : kind, 14)),
      h("code", { class: "entity-name", title: entity.id }, shortName(entity.id)),
      h("span", { class: "badges" }),
      h("span", { class: "seen" }));
    row.addEventListener("mouseenter", () => this.hover(undefined, entity.id));
    row.addEventListener("mouseleave", () => this.hover(undefined, undefined));
    row.addEventListener("focus", () => this.hover(undefined, entity.id));
    row.addEventListener("blur", () => this.hover(undefined, undefined));
    return row;
  }

  private updateEntity(row: Element, entity: Entity, state: DashboardState): void {
    const links = state.linksOf(entity.id);
    const tone = state.entityTone(entity.id);
    row.className = `entity tone-${tone}${entity.conflict ? " conflict" : ""}${entity.changedBy.size ? " changed" : ""}`;

    const badges: { key: string; node: () => Element }[] = [];
    for (const link of links.filter((l) => l.claim)) {
      badges.push({ key: `claim:${link.agent}`, node: () => badge("lock", link.agent, "claim", state.agents.get(link.agent), `Claimed by ${link.agent}`) });
    }
    for (const link of links.filter((l) => l.waiting)) {
      badges.push({ key: `wait:${link.agent}`, node: () => badge("hourglass", link.agent, "wait", state.agents.get(link.agent), `${link.agent} is waiting for it`) });
    }
    for (const agent of entity.changedBy) {
      badges.push({ key: `change:${agent}`, node: () => badge("pencil", agent, "change", state.agents.get(agent), `Changed in ${agent}'s workspace`) });
    }
    if (entity.landed) badges.push({ key: "landed", node: () => badge("merge", "landed", "landed", undefined, "Changed on the target branch") });
    if (entity.conflict) badges.push({ key: "conflict", node: () => badge("alert", "conflict", "conflict", undefined, "Both sides changed it in a merge") });
    syncList(row.querySelector(".badges")!, badges, (b) => b.key, (b) => b.node(), () => undefined);

    const readers = links.filter((l) => l.context);
    syncList(row.querySelector(".seen")!, readers, (l) => l.agent,
      (l) => {
        const dot = h("span", { class: "seen-dot" });
        dot.style.setProperty("--agent", agentColor(state.agents.get(l.agent)));
        return dot;
      },
      (dot, l) => {
        dot.className = `seen-dot${l.staleness ? ` stale-${l.staleness}` : ""}${l.warned ? " warned" : ""}`;
        dot.setAttribute("title", readerTitle(l));
      });

    const signature = `${entity.revision}|${tone}|${entity.conflict}`;
    const previous = this.revisions.get(entity.id);
    if (previous !== undefined && previous !== signature) flash(row);
    this.revisions.set(entity.id, signature);
  }

  // --- hover and edges ---------------------------------------------------------------

  private hover(agent: string | undefined, entity: string | undefined): void {
    this.hoverAgent = agent;
    this.hoverEntity = entity;
    this.applyHover();
    this.queueEdges();
  }

  private applyHover(): void {
    const agent = this.hoverAgent;
    const entity = this.hoverEntity;
    toggle(this.root, "focusing", agent !== undefined || entity !== undefined);
    const state = this.state;
    for (const card of Array.from(this.agentsEl.children)) {
      const id = card.getAttribute("data-key") ?? "";
      const related = agent === id || (entity !== undefined && state?.links.has(`${id}|${entity}`) === true);
      toggle(card, "related", related);
    }
    for (const row of Array.from(this.filesEl.querySelectorAll(".entity"))) {
      const id = row.getAttribute("data-key") ?? "";
      const related = entity === id || (agent !== undefined && state?.links.has(`${agent}|${id}`) === true);
      toggle(row, "related", related);
    }
  }

  private queueEdges(): void {
    if (this.edgesQueued) return;
    this.edgesQueued = true;
    requestAnimationFrame(() => {
      this.edgesQueued = false;
      this.drawEdges();
    });
  }

  private drawEdges(): void {
    const state = this.state;
    if (!state) return;
    const box = this.root.getBoundingClientRect();
    this.svg.setAttribute("width", String(this.root.scrollWidth));
    this.svg.setAttribute("height", String(this.root.scrollHeight));
    const edges: Edge[] = [];
    for (const link of state.links.values()) {
      const agent = state.agents.get(link.agent);
      const working = agent !== undefined && state.phase(agent) === "working";
      for (const kind of edgeKinds(link, this.hoverAgent, this.hoverEntity, working)) {
        const d = this.path(link.agent, link.entity, box);
        if (d) edges.push({ id: `${kind}:${link.agent}|${link.entity}`, kind, agent: link.agent, d });
      }
    }
    // A waiting agent is tied to the agents that hold what it waits for.
    for (const agent of state.agents.values()) {
      for (const holder of state.blockers(agent.id)) {
        const d = this.agentPath(agent.id, holder, box);
        if (d) edges.push({ id: `blocked:${agent.id}|${holder}`, kind: "blocked", agent: agent.id, d });
      }
    }
    syncList(this.svg, edges, (e) => e.id,
      (e) => {
        const path = document.createElementNS(SVG, "path");
        path.setAttribute("class", `edge ${e.kind}`);
        if (e.kind === "claim") path.setAttribute("pathLength", "1");
        path.style.setProperty("--agent", agentColor(state.agents.get(e.agent)));
        return path;
      },
      (path, e) => {
        if (path.getAttribute("d") !== e.d) path.setAttribute("d", e.d);
      });
  }

  /** An arc on the left of the agent column, from a waiting agent to the one it waits on. */
  private agentPath(fromId: string, toId: string, box: DOMRect): string | undefined {
    const from = this.agentsEl.querySelector<HTMLElement>(`[data-key="${CSS.escape(fromId)}"]`);
    const to = this.agentsEl.querySelector<HTMLElement>(`[data-key="${CSS.escape(toId)}"]`);
    if (!from || !to) return undefined;
    const a = from.getBoundingClientRect();
    const b = to.getBoundingClientRect();
    const x1 = a.left - box.left + this.root.scrollLeft;
    const y1 = a.top + a.height / 2 - box.top + this.root.scrollTop;
    const x2 = b.left - box.left + this.root.scrollLeft;
    const y2 = b.top + b.height / 2 - box.top + this.root.scrollTop;
    const bulge = Math.min(x1, x2) - 18;
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${bulge.toFixed(1)} ${y1.toFixed(1)}, ${bulge.toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  }

  /** A curve from the agent card's right edge to the entity row (or its file header). */
  private path(agentId: string, entityId: string, box: DOMRect): string | undefined {
    const card = this.agentsEl.querySelector<HTMLElement>(`[data-key="${CSS.escape(agentId)}"]`);
    const file = this.filesEl.querySelector<HTMLElement>(`[data-key="${CSS.escape(fileOf(entityId))}"]`);
    if (!card || !file) return undefined;
    const row = file.querySelector<HTMLElement>(`.entity[data-key="${CSS.escape(entityId)}"]`);
    const target = (row ?? file.querySelector<HTMLElement>(".file-head"))!;
    const a = card.getBoundingClientRect();
    const b = target.getBoundingClientRect();
    const x1 = a.right - box.left + this.root.scrollLeft;
    const y1 = a.top + a.height / 2 - box.top + this.root.scrollTop;
    const x2 = b.left - box.left + this.root.scrollLeft;
    const y2 = b.top + b.height / 2 - box.top + this.root.scrollTop;
    const dx = Math.max(40, (x2 - x1) / 2);
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  }
}

function edgeKinds(link: Link, hoverAgent: string | undefined, hoverEntity: string | undefined, working: boolean): Edge["kind"][] {
  const kinds: Edge["kind"][] = [];
  if (link.claim) kinds.push("claim");
  if (link.claim && working) kinds.push("flow"); // dots moving along: it is editing this now
  if (link.waiting) kinds.push("wait");
  const hovered = hoverAgent === link.agent || hoverEntity === link.entity;
  if (link.context && hovered && !link.claim && !link.waiting) kinds.push("context");
  return kinds;
}

/** Files with something shown, busiest first, tests after code. */
export function groupFiles(state: DashboardState): FileGroup[] {
  const files = new Map<string, FileGroup>();
  const shown = new Set<string>([...state.links.values()].map((l) => l.entity));
  for (const entity of state.entities.values()) {
    if (!shown.has(entity.id) && !entity.conflict && entity.changedBy.size === 0) continue;
    const path = fileOf(entity.id);
    let group = files.get(path);
    if (!group) {
      group = { path, test: isTestFile(path), entities: [], activity: 0 };
      files.set(path, group);
    }
    group.entities.push(entity);
    const links = state.linksOf(entity.id);
    group.activity +=
      links.filter((l) => l.claim || l.waiting || l.staleness).length +
      entity.changedBy.size + entity.landed + (entity.conflict ? 3 : 0);
  }
  return [...files.values()].sort(
    (a, b) => Number(a.test) - Number(b.test) || b.activity - a.activity || a.path.localeCompare(b.path),
  );
}

function describeActivity(agent: Agent, state: DashboardState): Activity {
  const phase = state.phase(agent);
  const merge = state.pendingMerge(agent.id);
  switch (phase) {
    case "incomplete":
      return { name: "alert", text: `Landed no work: ${agent.incompleteReason ?? "unknown"}`, cls: phase };
    case "failed":
      return { name: "x", text: `Exited with code ${agent.returncode ?? "?"}`, cls: phase };
    case "done": {
      const landed = agent.landed ? `${agent.landed} merge${agent.landed > 1 ? "s" : ""} landed` : "Finished";
      return { name: "check", text: landed, cls: phase };
    }
    case "waiting": {
      const by = state.blockers(agent.id);
      const what = shortName(agent.waitingFor ?? "");
      return { name: "hourglass", text: `Waiting for ${what}${by.length ? ` (held by ${by.join(", ")})` : ""}`, cls: phase };
    }
    case "merging": {
      const place = merge ? state.openMerges().indexOf(merge) : -1;
      const where = place === 0 ? "Merging now" : place > 0 ? `In the merge queue (${place} ahead)` : "In the merge queue";
      return { name: "merge", text: `${where}: ${merge?.message ?? ""}`, cls: phase };
    }
    default: {
      const last = agent.lastAction?.text;
      return { name: "spinner", text: last ? capitalize(last.replace(`${agent.id} `, "")) : "Starting…", cls: phase };
    }
  }
}

/** A small clock whose minute hand sweeps (CSS), shown while an agent waits. */
function clockFace(): SVGElement {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "20");
  svg.setAttribute("height", "20");
  svg.setAttribute("class", "icon clock-face");
  svg.setAttribute("aria-hidden", "true");
  const part = (tag: string, attrs: Record<string, string>): SVGElement => {
    const el = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    svg.append(el);
    return el;
  };
  part("circle", { cx: "12", cy: "12", r: "9.5", class: "rim" });
  part("line", { x1: "12", y1: "12", x2: "12", y2: "7.5", class: "hour" });
  part("line", { x1: "12", y1: "12", x2: "12", y2: "4.8", class: "minute" });
  part("circle", { cx: "12", cy: "12", r: "1.3", class: "pin" });
  return svg;
}

function label(cls: string): string {
  return { working: "Working", waiting: "Waiting", merging: "Merging", done: "Done", failed: "Failed", incomplete: "No work landed" }[cls] ?? cls;
}

function badge(name: IconName, text: string, cls: string, agent: Agent | undefined, title: string): Element {
  const node = h("span", { class: `badge ${cls}`, title }, icon(name, 12), h("span", {}, text));
  if (agent) (node as HTMLElement).style.setProperty("--agent", agentColor(agent));
  return node;
}

function readerTitle(link: Link): string {
  const states: Record<string, string> = {
    predicted: "claimed by another agent since",
    pending: "changed by another agent since",
    confirmed: "changed on the target branch since",
  };
  const stale = link.staleness ? `; ${states[link.staleness]}` : "";
  return `In ${link.agent}'s context${stale}${link.warned ? " (warned)" : ""}`;
}

function splitPath(path: string): [string, string] {
  const cut = path.lastIndexOf("/");
  return cut < 0 ? ["", path] : [path.slice(0, cut + 1), path.slice(cut + 1)];
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
