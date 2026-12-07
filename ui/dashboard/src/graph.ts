// Agents <-> entities graph: claim edges solid, context edges dashed, amber/red states.
// Layout is deterministic: agents in a column on the left, entities in one column per file,
// so the picture stays stable as links come and go.

import cytoscape from "cytoscape";

import { type DashboardState, shortName } from "./state";

type Element = cytoscape.ElementDefinition;
type Position = { x: number; y: number };

const AGENT_GAP = 80;
const ENTITY_GAP = 56;
const FIRST_FILE_X = 280;
const FILE_GAP = 210;

export class GraphView {
  private readonly cy: cytoscape.Core;

  constructor(container: HTMLElement) {
    this.cy = cytoscape({
      container,
      style: styles(),
      minZoom: 0.3,
      maxZoom: 2.5,
    });
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      this.cy.style(styles());
    });
  }

  clear(): void {
    this.cy.elements().remove();
  }

  render(state: DashboardState): void {
    const wanted = new Map<string, Element>();
    for (const agent of state.agents.values()) {
      wanted.set(`agent:${agent.id}`, {
        data: { id: `agent:${agent.id}`, label: agent.id },
        classes: `agent ${agent.status}`,
      });
    }
    const shown = new Set<string>();
    for (const link of state.links.values()) {
      shown.add(link.entity);
      if (!state.agents.has(link.agent)) continue;
      const tone = link.staleness ? (link.staleness === "predicted" ? "amber" : "red") : "";
      if (link.context) {
        const id = `ctx:${link.agent}|${link.entity}`;
        wanted.set(id, edge(id, link.agent, link.entity, `context ${tone}`));
      }
      if (link.claim) {
        const id = `claim:${link.agent}|${link.entity}`;
        wanted.set(id, edge(id, link.agent, link.entity, "claim"));
      }
      if (link.waiting) {
        const id = `wait:${link.agent}|${link.entity}`;
        wanted.set(id, edge(id, link.agent, link.entity, "wait"));
      }
    }
    for (const entity of state.entities.values()) {
      if (!shown.has(entity.id) && !entity.conflict) continue;
      const [file] = entity.id.split("::");
      wanted.set(`entity:${entity.id}`, {
        data: { id: `entity:${entity.id}`, label: `${shortName(entity.id)}\n${file}` },
        classes: [
          "entity",
          state.entityTone(entity.id),
          entity.changedBy.size > 0 ? "changed" : "",
          entity.conflict ? "conflict" : "",
        ].join(" "),
      });
    }
    this.sync(wanted, positions(wanted));
  }

  private sync(wanted: Map<string, Element>, at: Map<string, Position>): void {
    let structureChanged = false;
    this.cy.batch(() => {
      this.cy.elements().forEach((element) => {
        if (!wanted.has(element.id())) {
          element.remove();
          structureChanged = true;
        }
      });
      const nodes = [...wanted.values()].filter((e) => !e.data.source);
      const edges = [...wanted.values()].filter((e) => e.data.source);
      for (const definition of [...nodes, ...edges]) {
        const id = definition.data.id as string;
        const existing = this.cy.getElementById(id);
        if (existing.empty()) {
          this.cy.add({ ...definition, position: at.get(id) ?? { x: 0, y: 0 } });
          structureChanged = true;
        } else {
          existing.data(definition.data);
          existing.classes(definition.classes ?? "");
        }
      }
    });
    if (structureChanged) {
      this.cy
        .layout({
          name: "preset",
          positions: Object.fromEntries(at),
          animate: true,
          animationDuration: 350,
          fit: true,
          padding: 40,
        })
        .run();
    }
  }
}

/** Agents stacked on the left; entities in one column per file, sorted, all centered at y=0. */
function positions(wanted: Map<string, Element>): Map<string, Position> {
  const agents: string[] = [];
  const files = new Map<string, string[]>();
  for (const id of wanted.keys()) {
    if (id.startsWith("agent:")) agents.push(id);
    if (id.startsWith("entity:")) {
      const file = id.slice("entity:".length).split("::")[0] ?? "";
      files.set(file, [...(files.get(file) ?? []), id]);
    }
  }
  const at = new Map<string, Position>();
  column(agents.sort(), 0, AGENT_GAP, at);
  [...files.keys()].sort().forEach((file, i) => {
    column((files.get(file) ?? []).sort(), FIRST_FILE_X + i * FILE_GAP, ENTITY_GAP, at);
  });
  return at;
}

function column(ids: string[], x: number, gap: number, at: Map<string, Position>): void {
  const top = (-(ids.length - 1) * gap) / 2;
  ids.forEach((id, i) => at.set(id, { x, y: top + i * gap }));
}

function edge(id: string, agent: string, entity: string, classes: string): Element {
  return {
    data: { id, source: `agent:${agent}`, target: `entity:${entity}` },
    classes,
  };
}

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function styles(): cytoscape.StylesheetJson {
  const c = {
    text: cssVar("--text"),
    muted: cssVar("--muted"),
    surface: cssVar("--surface"),
    border: cssVar("--border"),
    agent: cssVar("--agent"),
    agentText: cssVar("--agent-text"),
    amber: cssVar("--amber"),
    red: cssVar("--red"),
    claim: cssVar("--claim"),
  };
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-family": "Inter, system-ui, sans-serif",
        "font-size": 11,
        "text-wrap": "wrap",
        "text-valign": "center",
        "text-halign": "center",
        color: c.text,
      },
    },
    {
      selector: "node.agent",
      style: {
        shape: "round-rectangle",
        width: 86,
        height: 34,
        "background-color": c.agent,
        color: c.agentText,
        "font-weight": 600,
        "font-size": 12,
      },
    },
    { selector: "node.agent.exited", style: { opacity: 0.55 } },
    {
      selector: "node.agent.incomplete",
      style: { opacity: 0.7, "border-width": 3, "border-color": c.red },
    },
    {
      selector: "node.entity",
      style: {
        shape: "round-rectangle",
        width: 150,
        height: 40,
        "background-color": c.surface,
        "border-width": 1.5,
        "border-color": c.border,
      },
    },
    { selector: "node.entity.changed", style: { "border-width": 3, "border-style": "double" } },
    { selector: "node.entity.amber", style: { "border-color": c.amber, "border-width": 3 } },
    { selector: "node.entity.red", style: { "border-color": c.red, "border-width": 3 } },
    { selector: "node.entity.conflict", style: { "background-color": c.red, color: c.surface } },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "curve-style": "bezier",
        "line-color": c.muted,
        "target-arrow-shape": "none",
      },
    },
    { selector: "edge.context", style: { "line-style": "dashed", "line-dash-pattern": [6, 4] } },
    { selector: "edge.claim", style: { width: 3, "line-color": c.claim } },
    {
      selector: "edge.wait",
      style: {
        "line-style": "dotted",
        "line-color": c.amber,
        width: 2.5,
        "target-arrow-shape": "triangle",
        "target-arrow-color": c.amber,
      },
    },
    { selector: "edge.amber", style: { "line-color": c.amber, width: 2.5 } },
    { selector: "edge.red", style: { "line-color": c.red, width: 2.5 } },
  ];
}
