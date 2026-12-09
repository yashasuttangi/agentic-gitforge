// Dashboard state, built only by folding events in order (no DOM; unit-tested).

import type { LoggedEvent, Payloads, RunInfo, StalenessKind } from "./types";

export type AgentStatus = "running" | "exited" | "incomplete";
export type Tone = "info" | "warn" | "bad" | "good";
export type EntityTone = "normal" | "amber" | "red";
export type MergeStatus = "queued" | "conflict" | "testing" | "accepted" | "rejected";

export interface Agent {
  id: string;
  role: string;
  status: AgentStatus;
  returncode?: number;
}

/** One agent's relation to one entity: in its context (dashed), claimed (solid), stale. */
export interface Link {
  agent: string;
  entity: string;
  context: boolean;
  claim: boolean;
  waiting: boolean; // the agent waits for another agent's claim on it
  staleness?: StalenessKind;
  warned: boolean; // a notice about it reached the agent
}

export interface Entity {
  id: string;
  changedBy: Set<string>;
  conflict: boolean;
}

export interface Merge {
  id: string;
  agent: string;
  message: string;
  status: MergeStatus;
  conflictEntities: string[];
  resolved?: boolean;
  testsPassed?: boolean;
  reason?: string;
  details?: string;
  commit?: string;
}

export interface FeedItem {
  ts: string;
  text: string;
  tone: Tone;
}

export const FEED_LIMIT = 200;
const SEVERITY: Record<StalenessKind, number> = { predicted: 1, pending: 2, confirmed: 3 };

export class DashboardState {
  run: RunInfo | undefined;
  readonly agents = new Map<string, Agent>();
  readonly entities = new Map<string, Entity>();
  readonly links = new Map<string, Link>();
  readonly merges = new Map<string, Merge>();
  readonly feed: FeedItem[] = [];
  readonly counters = {
    calls: 0, notices: 0, claims: 0, waits: 0, decisions: 0, accepted: 0, rejected: 0,
    tokens: 0, cost: 0, unpriced: 0,
  };
  lastEventId = 0;

  apply(event: LoggedEvent): void {
    this.lastEventId = event.id;
    const handler = HANDLERS[event.type as keyof Payloads];
    if (handler) handler(this, event.payload as never, event.ts);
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

  // --- helpers used by the handlers ---------------------------------------------

  entity(id: string): Entity {
    let entity = this.entities.get(id);
    if (!entity) {
      entity = { id, changedBy: new Set(), conflict: false };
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

  log(ts: string, text: string, tone: Tone = "info"): void {
    this.feed.push({ ts, text, tone });
    if (this.feed.length > FEED_LIMIT) this.feed.splice(0, this.feed.length - FEED_LIMIT);
  }
}

export function linkKey(agent: string, entity: string): string {
  return `${agent}|${entity}`;
}

/** "shop/pricing.py::calculate_price" -> "calculate_price" */
export function shortName(entityId: string): string {
  return entityId.split("::")[1] ?? entityId;
}

type Handlers = { [K in keyof Payloads]: (s: DashboardState, p: Payloads[K], ts: string) => void };

const HANDLERS: Partial<Handlers> = {
  AgentStarted(s, p, ts) {
    s.agents.set(p.agent_id, { id: p.agent_id, role: p.role, status: "running" });
    s.log(ts, `${p.agent_id} started on ${p.branch}`);
  },
  AgentExited(s, p, ts) {
    const agent = s.agents.get(p.agent_id);
    if (agent) Object.assign(agent, { status: "exited", returncode: p.returncode });
    s.log(ts, `${p.agent_id} exited (${p.returncode})`, p.returncode === 0 ? "info" : "bad");
  },
  ModelCallPerceived(s, p) {
    s.counters.calls += 1;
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
    s.counters.tokens +=
      p.input_tokens + (p.cache_write_tokens ?? 0) + (p.cache_read_tokens ?? 0) + p.output_tokens;
    if (typeof p.cost_usd === "number") s.counters.cost += p.cost_usd;
    else s.counters.unpriced += 1;
  },
  ClaimAcquired(s, p, ts) {
    s.counters.claims += 1;
    s.link(p.agent_id, p.entity_id).claim = true;
    s.log(ts, `${p.agent_id} claimed ${shortName(p.entity_id)}`);
  },
  ClaimReleased(s, p) {
    const link = s.links.get(linkKey(p.agent_id, p.entity_id));
    if (link) {
      link.claim = false;
      s.prune(link);
    }
  },
  ClaimRejected(s, p, ts) {
    s.log(ts, `${p.agent_id} could not claim ${shortName(p.entity_id)} (held by ${p.holders.join(", ")})`, "warn");
  },
  EntityChanged(s, p) {
    const entity = s.entity(p.entity_id);
    if (p.base_version === p.new_version) entity.changedBy.delete(p.agent_id);
    else entity.changedBy.add(p.agent_id);
  },
  StalenessDetected(s, p, ts) {
    const link = s.link(p.agent_id, p.entity_id);
    if (!link.staleness || SEVERITY[p.kind] > SEVERITY[link.staleness]) link.staleness = p.kind;
    const cause = p.cause_agent_id ?? "the target branch";
    const what = p.kind === "predicted" ? `claimed by ${cause}` : `changed by ${cause}`;
    s.log(ts, `${shortName(p.entity_id)}, seen by ${p.agent_id}, ${what}`, p.kind === "predicted" ? "warn" : "bad");
  },
  NoticeDelivered(s, p, ts) {
    s.counters.notices += 1;
    s.link(p.agent_id, p.entity_id).warned = true;
    s.log(ts, `${p.agent_id} warned about ${shortName(p.entity_id)} (${p.kind})`, "warn");
  },
  NoticeDropped(s, p, ts) {
    s.log(ts, `notice for ${p.agent_id} on ${shortName(p.entity_id)} dropped: ${p.reason}`);
  },
  MainUpdated(s, p, ts) {
    const count = Object.keys(p.changed).length;
    s.log(ts, `${s.run?.target_branch ?? "target"} moved to ${p.new_commit.slice(0, 8)} (${count} entities)`);
  },
  WorkSubmitted(s, p, ts) {
    s.merges.set(p.submission_id, {
      id: p.submission_id,
      agent: p.agent_id,
      message: p.message,
      status: "queued",
      conflictEntities: [],
    });
    s.log(ts, `${p.agent_id} submitted "${p.message}"`);
  },
  MergeConflictDetected(s, p, ts) {
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "conflict", conflictEntities: p.entities });
    for (const id of p.entities) s.entity(id).conflict = true;
    s.log(ts, `merge conflict in ${p.entities.map(shortName).join(", ") || "non-code lines"}`, "bad");
  },
  ResolverFinished(s, p) {
    const merge = s.merges.get(p.submission_id);
    if (merge) merge.resolved = p.resolved;
  },
  VerificationFinished(s, p) {
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "testing", testsPassed: p.passed });
  },
  MergeAccepted(s, p, ts) {
    s.counters.accepted += 1;
    const merge = s.merges.get(p.submission_id);
    if (merge) {
      Object.assign(merge, { status: "accepted", commit: p.commit });
      for (const id of merge.conflictEntities) s.entity(id).conflict = false;
    }
    s.log(ts, `${p.agent_id}'s work landed on ${p.target_branch} (${p.commit.slice(0, 8)})`, "good");
  },
  MergeRejected(s, p, ts) {
    s.counters.rejected += 1;
    const merge = s.merges.get(p.submission_id);
    if (merge) Object.assign(merge, { status: "rejected", reason: p.reason, details: p.details });
    s.log(ts, `${p.agent_id}'s submission rejected: ${p.reason}`, "bad");
  },
  EngineError(s, p, ts) {
    s.log(ts, `engine error in ${p.source}: ${p.message}`, "bad");
  },
  AgentIncomplete(s, p, ts) {
    const agent = s.agents.get(p.agent_id);
    if (agent) agent.status = "incomplete";
    s.log(ts, `${p.agent_id} landed no work: ${p.reason}`, "bad");
  },
  ClaimWaiting(s, p, ts) {
    s.link(p.agent_id, p.entity_id).waiting = true;
    const place = p.position > 1 ? ` (#${p.position} in line)` : "";
    s.log(ts, `${p.agent_id} waits for ${shortName(p.entity_id)} held by ${p.holders.join(", ")}${place}`, "warn");
  },
  ClaimWaitEnded(s, p, ts) {
    const link = s.links.get(linkKey(p.agent_id, p.entity_id));
    if (link) {
      link.waiting = false;
      s.prune(link);
    }
    if (p.outcome === "granted") {
      s.counters.waits += 1;
      s.log(ts, `${p.agent_id} got ${shortName(p.entity_id)} after ${(p.waited_ms / 1000).toFixed(1)}s`, "good");
    } else if (p.outcome === "timed_out") {
      s.log(ts, `${p.agent_id} stopped waiting for ${shortName(p.entity_id)} (timed out)`, "warn");
    }
  },
  ClaimReleaseDeferred(s, p, ts) {
    s.log(ts, `${p.agent_id} keeps ${shortName(p.entity_id)} until its change lands (${p.waiting.join(", ")} waiting)`);
  },
  DeadlockDetected(s, p, ts) {
    s.log(ts, `deadlock: ${[...p.cycle, p.cycle[0]].join(" → ")} over ${shortName(p.entity_id)}`, "bad");
  },
  CoordinationStarted(s, p, ts) {
    s.log(ts, `coordinator started on ${p.case_id} (${p.agents.join(", ")})`, "warn");
  },
  CoordinationDecided(s, p, ts) {
    s.counters.decisions += 1;
    const by = p.decided_by === "coordinator" ? "" : ` (${p.decided_by})`;
    s.log(ts, `${p.case_id} decided${by}: ${p.summary}`, p.decided_by === "coordinator" ? "good" : "warn");
  },
  CoordinatorMessageDelivered(s, p, ts) {
    s.log(ts, `${p.agent_id} received the coordinator's instruction (${p.case_id})`);
  },
};
