// Dashboard state, built only by folding events in order (no DOM; unit-tested).

import { shortName } from "./format";
import type { IconName } from "./icons";
import type { LoggedEvent, Payloads, RunInfo, StalenessKind } from "./types";

export { shortName } from "./format";

export type AgentStatus = "running" | "exited" | "incomplete";
export type Tone = "info" | "warn" | "bad" | "good";
export type EntityTone = "normal" | "amber" | "red";
export type MergeStatus = "queued" | "conflict" | "testing" | "accepted" | "rejected";
/** What an agent is doing now, as the board, the KPIs and the merge graph show it. */
export type Phase = "working" | "waiting" | "merging" | "done" | "failed" | "incomplete";
export const PHASES: readonly Phase[] = ["working", "waiting", "merging", "done", "failed", "incomplete"];

export interface Agent {
  id: string;
  role: string;
  status: AgentStatus;
  color: number; // index into the agent palette, in start order
  returncode?: number;
  waitingFor?: string;
  waitingHolders?: string[]; // holders when the wait started (the live ones come from claims)
  incompleteReason?: string;
  calls: number;
  tokens: number;
  cost: number;
  unpriced: number; // calls without a known price
  notices: number;
  submissions: number;
  landed: number;
  lastAction?: FeedItem;
}

/** One agent's relation to one entity: in its context, claimed, waited for, stale. */
export interface Link {
  agent: string;
  entity: string;
  context: boolean;
  claim: boolean;
  waiting: boolean;
  staleness?: StalenessKind;
  warned: boolean; // a notice about it reached the agent
}

export interface Entity {
  id: string;
  changedBy: Set<string>;
  conflict: boolean;
  landed: number; // times it changed on the target branch
  revision: number; // bumps on every change, so views can flash it
}

export interface Merge {
  id: string;
  agent: string;
  message: string;
  status: MergeStatus;
  conflictEntities: string[];
  resolved?: boolean;
  testsPassed?: boolean;
  testMs?: number;
  reason?: string;
  details?: string;
  commit?: string;
  submittedTs: string;
}

export interface Case {
  id: string;
  agents: string[];
  status: "deciding" | "decided";
  summary?: string;
  decidedBy?: string;
}

/** A piece of a feed line: text, or a reference the view renders as a chip. */
export type Part = string | { agent: string } | { entity: string } | { code: string };

export interface FeedItem {
  seq: number;
  ts: string;
  text: string; // plain-text rendering of ``parts``
  parts: Part[];
  tone: Tone;
  icon: IconName;
  agent?: string; // the agent the line is about, if any
}

export const FEED_LIMIT = 200;
const SEVERITY: Record<StalenessKind, number> = { predicted: 1, pending: 2, confirmed: 3 };

export class DashboardState {
  run: RunInfo | undefined;
  readonly agents = new Map<string, Agent>();
  readonly entities = new Map<string, Entity>();
  readonly links = new Map<string, Link>();
  readonly merges = new Map<string, Merge>();
  readonly cases = new Map<string, Case>();
  readonly feed: FeedItem[] = [];
  readonly counters = {
    calls: 0, notices: 0, claims: 0, waits: 0, decisions: 0, accepted: 0, rejected: 0,
    tokens: 0, cost: 0, unpriced: 0,
  };
  lastEventId = 0;
  head: string | undefined; // the target branch's commit after the latest merge
  private seq = 0;

  apply(event: LoggedEvent): void {
    this.lastEventId = event.id;
    const handler = HANDLERS[event.type as keyof Payloads];
    if (handler) handler(this, event.payload as never, event.ts);
  }

  /** Every agent has exited and nothing is left in the merge queue. */
  get finished(): boolean {
    if (this.agents.size === 0) return false;
    const agentsDone = [...this.agents.values()].every((a) => a.status !== "running");
    const queueDone = [...this.merges.values()].every((m) => m.status === "accepted" || m.status === "rejected");
    return agentsDone && queueDone;
  }

  /** red: changed under someone (pending/confirmed) or in a merge conflict; amber: predicted. */
  entityTone(entityId: string): EntityTone {
    if (this.entities.get(entityId)?.conflict) return "red";
    let worst = 0;
    for (const link of this.links.values()) {
      if (link.entity === entityId && link.staleness) worst = Math.max(worst, SEVERITY[link.staleness]);
    }
    return worst >= SEVERITY.pending ? "red" : worst === SEVERITY.predicted ? "amber" : "normal";
  }

  linksOf(entityId: string): Link[] {
    return [...this.links.values()].filter((link) => link.entity === entityId);
  }

  /** The agent's open submission, if it has one in the merge queue. */
  pendingMerge(agentId: string): Merge | undefined {
    return [...this.merges.values()].find(
      (m) => m.agent === agentId && m.status !== "accepted" && m.status !== "rejected",
    );
  }

  /** Agents holding a claim on the entity ``agentId`` waits for (blocking it). */
  blockers(agentId: string): string[] {
    const agent = this.agents.get(agentId);
    if (!agent?.waitingFor) return [];
    const holders = this.linksOf(agent.waitingFor).filter((l) => l.claim && l.agent !== agentId).map((l) => l.agent);
    return holders.length ? holders : (agent.waitingHolders ?? []);
  }

  /** Agents waiting for something ``agentId`` holds. */
  blocking(agentId: string): string[] {
    return [...this.agents.values()].filter((a) => a.id !== agentId && this.blockers(a.id).includes(agentId)).map((a) => a.id);
  }

  /** Entities ``agentId`` holds a claim on. */
  held(agentId: string): string[] {
    return [...this.links.values()].filter((l) => l.agent === agentId && l.claim).map((l) => l.entity);
  }

  /** Submissions still in the queue, oldest first: the queue merges them in this order. */
  openMerges(): Merge[] {
    return [...this.merges.values()].filter((m) => m.status !== "accepted" && m.status !== "rejected");
  }

  /**
   * Working until it submits; merging while its work is queued (even after it exits); done only
   * once it exited and nothing of it is left in the queue; red when it failed or landed nothing.
   */
  phase(agent: Agent): Phase {
    if (agent.status === "incomplete") return "incomplete";
    if (agent.status === "exited" && agent.returncode !== undefined && agent.returncode !== 0) return "failed";
    if (agent.waitingFor && agent.status === "running") return "waiting";
    if (this.pendingMerge(agent.id)) return "merging";
    return agent.status === "running" ? "working" : "done";
  }

  phaseCounts(): Record<Phase, number> {
    const counts = Object.fromEntries(PHASES.map((p) => [p, 0])) as Record<Phase, number>;
    for (const agent of this.agents.values()) counts[this.phase(agent)] += 1;
    return counts;
  }

  // --- helpers used by the handlers ---------------------------------------------

  agent(id: string): Agent {
    let agent = this.agents.get(id);
    if (!agent) {
      agent = {
        id, role: "dev", status: "running", color: this.agents.size,
        calls: 0, tokens: 0, cost: 0, unpriced: 0, notices: 0, submissions: 0, landed: 0,
      };
      this.agents.set(id, agent);
    }
    return agent;
  }

  entity(id: string): Entity {
    let entity = this.entities.get(id);
    if (!entity) {
      entity = { id, changedBy: new Set(), conflict: false, landed: 0, revision: 0 };
      this.entities.set(id, entity);
    }
    return entity;
  }

  link(agent: string, entity: string): Link {
    const key = linkKey(agent, entity);
    let link = this.links.get(key);
    if (!link) {
      this.entity(entity);
      link = { agent, entity, context: false, claim: false, waiting: false, warned: false };
      this.links.set(key, link);
    }
    return link;
  }

  prune(link: Link): void {
    if (!link.context && !link.claim && !link.waiting) this.links.delete(linkKey(link.agent, link.entity));
  }

  log(ts: string, parts: Part[], tone: Tone = "info", icon: IconName = "dot", agent?: string): void {
    this.seq += 1;
    const item: FeedItem = { seq: this.seq, ts, text: plain(parts), parts, tone, icon };
    if (agent !== undefined) {
      item.agent = agent;
      const known = this.agents.get(agent);
      if (known) known.lastAction = item;
    }
    this.feed.push(item);
    if (this.feed.length > FEED_LIMIT) this.feed.splice(0, this.feed.length - FEED_LIMIT);
  }
}

export function linkKey(agent: string, entity: string): string {
  return `${agent}|${entity}`;
}

function plain(parts: Part[]): string {
  return parts
    .map((part) => {
      if (typeof part === "string") return part;
      if ("agent" in part) return part.agent;
      if ("entity" in part) return shortName(part.entity);
      return part.code;
    })
    .join("");
}

/** ``a, b and c`` as parts, each an agent chip. */
function agentList(ids: string[]): Part[] {
  return ids.flatMap((id, i) => (i === 0 ? [{ agent: id }] : [", ", { agent: id }]));
}

type Handlers = { [K in keyof Payloads]: (s: DashboardState, p: Payloads[K], ts: string) => void };

const HANDLERS: Partial<Handlers> = {
  AgentStarted(s, p, ts) {
    const agent = s.agent(p.agent_id);
    agent.role = p.role;
    agent.status = "running";
    s.log(ts, [{ agent: p.agent_id }, " started on ", { code: p.branch }], "info", "play", p.agent_id);
  },
  AgentExited(s, p, ts) {
    const agent = s.agents.get(p.agent_id);
    if (agent) {
      if (agent.status !== "incomplete") agent.status = "exited";
      agent.returncode = p.returncode;
      delete agent.waitingFor;
      delete agent.waitingHolders;
    }
    const ok = p.returncode === 0;
    s.log(ts, [{ agent: p.agent_id }, ` exited (${p.returncode})`], ok ? "info" : "bad", ok ? "check" : "x", p.agent_id);
  },
  ModelCallPerceived(s, p) {
    s.counters.calls += 1;
    s.agent(p.agent_id).calls += 1;
    for (const link of [...s.links.values()]) {
      if (link.agent === p.agent_id && link.context && !(link.entity in p.context)) {
        link.context = false;
        delete link.staleness; // out of context: nothing stale to warn about
        link.warned = false;
        s.prune(link);
      }
    }
    for (const entity of Object.keys(p.context)) s.link(p.agent_id, entity).context = true;
  },
  ModelCallLogged(s, p) {
    const tokens =
      p.input_tokens + (p.cache_write_tokens ?? 0) + (p.cache_read_tokens ?? 0) + p.output_tokens;
    const agent = s.agent(p.agent_id);
    s.counters.tokens += tokens;
    agent.tokens += tokens;
    if (typeof p.cost_usd === "number") {
      s.counters.cost += p.cost_usd;
      agent.cost += p.cost_usd;
    } else {
      s.counters.unpriced += 1;
      agent.unpriced += 1;
    }
  },
  ClaimAcquired(s, p, ts) {
    s.counters.claims += 1;
    s.link(p.agent_id, p.entity_id).claim = true;
    s.log(ts, [{ agent: p.agent_id }, " claimed ", { entity: p.entity_id }], "info", "lock", p.agent_id);
  },
  ClaimReleased(s, p, ts) {
    const link = s.links.get(linkKey(p.agent_id, p.entity_id));
    if (link) {
      link.claim = false;
      s.prune(link);
    }
    s.log(ts, [{ agent: p.agent_id }, " released ", { entity: p.entity_id }], "info", "unlock", p.agent_id);
  },
  ClaimRejected(s, p, ts) {
    s.log(
      ts,
      [{ agent: p.agent_id }, " could not claim ", { entity: p.entity_id }, " (held by ", ...agentList(p.holders), ")"],
      "warn", "lock", p.agent_id,
    );
  },
  ClaimWaiting(s, p, ts) {
    s.counters.waits += 1; // counted when the wait starts, so it shows while it lasts
    s.link(p.agent_id, p.entity_id).waiting = true;
    const waiter = s.agent(p.agent_id);
    waiter.waitingFor = p.entity_id;
    waiter.waitingHolders = p.holders;
    const place = p.position > 1 ? ` (#${p.position} in line)` : "";
    s.log(
      ts,
      [{ agent: p.agent_id }, " waits for ", { entity: p.entity_id }, " held by ", ...agentList(p.holders), place],
      "warn", "hourglass", p.agent_id,
    );
  },
  ClaimWaitEnded(s, p, ts) {
    const link = s.links.get(linkKey(p.agent_id, p.entity_id));
    if (link) {
      link.waiting = false;
      s.prune(link);
    }
    const agent = s.agents.get(p.agent_id);
    if (agent?.waitingFor === p.entity_id) {
      delete agent.waitingFor;
      delete agent.waitingHolders;
    }
    if (p.outcome === "granted") {
      const waited = `${(p.waited_ms / 1000).toFixed(1)}s`;
      s.log(ts, [{ agent: p.agent_id }, " got ", { entity: p.entity_id }, ` after ${waited}`], "good", "unlock", p.agent_id);
    } else if (p.outcome === "timed_out") {
      s.log(ts, [{ agent: p.agent_id }, " stopped waiting for ", { entity: p.entity_id }, " (timed out)"], "warn", "hourglass", p.agent_id);
    }
  },
  ClaimReleaseDeferred(s, p, ts) {
    s.log(
      ts,
      [{ agent: p.agent_id }, " keeps ", { entity: p.entity_id }, " until its change lands (", ...agentList(p.waiting), " waiting)"],
      "info", "lock", p.agent_id,
    );
  },
  DeadlockDetected(s, p, ts) {
    const cycle = [...p.cycle, p.cycle[0] ?? p.agent_id].flatMap((id, i): Part[] =>
      i === 0 ? [{ agent: id }] : [" → ", { agent: id }],
    );
    s.log(ts, ["deadlock: ", ...cycle, " over ", { entity: p.entity_id }], "bad", "alert", p.agent_id);
  },
  CoordinationStarted(s, p, ts) {
    s.cases.set(p.case_id, { id: p.case_id, agents: p.agents, status: "deciding" });
    s.log(ts, ["coordinator started on ", { code: p.case_id }, " (", ...agentList(p.agents), ")"], "warn", "gavel");
  },
  CoordinationDecided(s, p, ts) {
    s.counters.decisions += 1;
    const entry = s.cases.get(p.case_id) ?? { id: p.case_id, agents: Object.keys(p.messages), status: "deciding" };
    Object.assign(entry, { status: "decided", summary: p.summary, decidedBy: p.decided_by });
    s.cases.set(p.case_id, entry);
    const by = p.decided_by === "coordinator" ? "" : ` (${p.decided_by})`;
    s.log(ts, [{ code: p.case_id }, ` decided${by}: ${p.summary}`], p.decided_by === "coordinator" ? "good" : "warn", "gavel");
  },
  CoordinatorMessageDelivered(s, p, ts) {
    s.log(ts, [{ agent: p.agent_id }, " received the coordinator's instruction (", { code: p.case_id }, ")"], "info", "send", p.agent_id);
  },
  AgentIncomplete(s, p, ts) {
    const agent = s.agent(p.agent_id);
    agent.status = "incomplete";
    agent.incompleteReason = p.reason;
    s.log(ts, [{ agent: p.agent_id }, ` landed no work: ${p.reason}`], "bad", "alert", p.agent_id);
  },
  EntityChanged(s, p) {
    const entity = s.entity(p.entity_id);
    if (p.base_version === p.new_version) entity.changedBy.delete(p.agent_id);
    else entity.changedBy.add(p.agent_id);
    entity.revision += 1;
  },
  StalenessDetected(s, p, ts) {
    const link = s.link(p.agent_id, p.entity_id);
    if (!link.staleness || SEVERITY[p.kind] > SEVERITY[link.staleness]) link.staleness = p.kind;
    const cause: Part = p.cause_agent_id ? { agent: p.cause_agent_id } : "the target branch";
    const what = p.kind === "predicted" ? " claimed by " : " changed by ";
    s.log(
      ts,
      [{ entity: p.entity_id }, ", seen by ", { agent: p.agent_id }, ",", what, cause],
      p.kind === "predicted" ? "warn" : "bad", p.kind === "predicted" ? "lock" : "pencil",
    );
  },
  NoticeDelivered(s, p, ts) {
    s.counters.notices += 1;
    s.link(p.agent_id, p.entity_id).warned = true;
    s.agent(p.agent_id).notices += 1;
    s.log(ts, [{ agent: p.agent_id }, " warned about ", { entity: p.entity_id }, ` (${p.kind})`], "warn", "bell", p.agent_id);
  },
  NoticeDropped(s, p, ts) {
    s.log(ts, ["notice for ", { agent: p.agent_id }, " on ", { entity: p.entity_id }, ` dropped: ${p.reason}`], "info", "bellOff");
  },
  MainUpdated(s, p, ts) {
    s.head = p.new_commit;
    for (const id of Object.keys(p.changed)) {
      const entity = s.entity(id);
      entity.landed += 1;
      entity.revision += 1;
    }
    const count = Object.keys(p.changed).length;
    const target = s.run?.target_branch ?? "target";
    s.log(ts, [{ code: target }, " moved to ", { code: p.new_commit.slice(0, 8) }, ` (${count} ${count === 1 ? "entity" : "entities"})`], "info", "commit");
  },
  WorkSubmitted(s, p, ts) {
    s.merges.set(p.submission_id, {
      id: p.submission_id,
      agent: p.agent_id,
      message: p.message,
      status: "queued",
      conflictEntities: [],
      submittedTs: ts,
    });
    s.agent(p.agent_id).submissions += 1;
    s.log(ts, [{ agent: p.agent_id }, ` submitted "${p.message}"`], "info", "send", p.agent_id);
  },
  MergeConflictDetected(s, p, ts) {
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "conflict", conflictEntities: p.entities });
    for (const id of p.entities) s.entity(id).conflict = true;
    const entities = p.entities.flatMap((id, i): Part[] => (i === 0 ? [{ entity: id }] : [", ", { entity: id }]));
    s.log(ts, ["merge conflict in ", ...(entities.length ? entities : ["non-code lines"])], "bad", "alert", p.agent_id);
  },
  ResolverFinished(s, p) {
    const merge = s.merges.get(p.submission_id);
    if (merge) merge.resolved = p.resolved;
  },
  VerificationFinished(s, p, ts) {
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "testing", testsPassed: p.passed, testMs: p.duration_ms });
    const agent = p.agent_id ?? merge?.agent;
    const who: Part[] = agent ? [" for ", { agent }] : [];
    s.log(
      ts,
      [`tests ${p.passed ? "passed" : "failed"}`, ...who, ` (${(p.duration_ms / 1000).toFixed(1)}s)`],
      p.passed ? "good" : "bad", "test", agent,
    );
  },
  MergeAccepted(s, p, ts) {
    s.counters.accepted += 1;
    const merge = s.merges.get(p.submission_id);
    if (merge) {
      Object.assign(merge, { status: "accepted", commit: p.commit });
      for (const id of merge.conflictEntities) s.entity(id).conflict = false;
    }
    s.agent(p.agent_id).landed += 1;
    s.log(
      ts,
      [{ agent: p.agent_id }, " landed work on ", { code: p.target_branch }, " (", { code: p.commit.slice(0, 8) }, ")"],
      "good", "merge", p.agent_id,
    );
  },
  MergeRejected(s, p, ts) {
    s.counters.rejected += 1;
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "rejected", reason: p.reason, details: p.details });
    s.log(ts, [{ agent: p.agent_id }, ` was rejected: ${p.reason}`], "bad", "x", p.agent_id);
  },
  EngineError(s, p, ts) {
    s.log(ts, [`engine error in ${p.source}: ${p.message}`], "bad", "alert");
  },
};
