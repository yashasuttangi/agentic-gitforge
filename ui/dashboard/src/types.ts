// Event shapes streamed by the dashboard server (mirrors gitforge/events/models.py).

export type StalenessKind = "predicted" | "pending" | "confirmed";
export type WaitOutcome = "granted" | "already_held" | "timed_out" | "deadlock" | "cancelled";

export interface RunInfo {
  id: string;
  repo: string;
  target_branch: string;
  base_commit: string;
  ts: string;
}

export interface LoggedEvent {
  id: number;
  type: string;
  ts: string;
  payload: Record<string, unknown>;
}

export type ServerMessage =
  | { type: "run"; run: RunInfo }
  | { type: "events"; events: LoggedEvent[] };

/** Typed payloads for the events the dashboard understands. */
export interface Payloads {
  AgentStarted: { agent_id: string; role: string; branch: string };
  AgentExited: { agent_id: string; returncode: number };
  ModelCallPerceived: { agent_id: string; call_id: string; context: Record<string, string> };
  ModelCallLogged: {
    agent_id: string;
    call_id: string;
    model: string;
    input_tokens: number;
    output_tokens: number;
    cache_write_tokens?: number; // absent in runs recorded before cost tracking
    cache_read_tokens?: number;
    cost_usd?: number | null;
  };
  ClaimAcquired: { agent_id: string; entity_id: string };
  ClaimReleased: { agent_id: string; entity_id: string };
  ClaimRejected: { agent_id: string; entity_id: string; holders: string[] };
  EntityChanged: {
    agent_id: string;
    entity_id: string;
    base_version: string | null;
    new_version: string | null;
  };
  StalenessDetected: {
    kind: StalenessKind;
    agent_id: string;
    entity_id: string;
    cause_agent_id: string | null;
  };
  NoticeDelivered: { agent_id: string; kind: StalenessKind; entity_id: string };
  NoticeDropped: { agent_id: string; kind: StalenessKind; entity_id: string; reason: string };
  MainUpdated: { old_commit: string; new_commit: string; changed: Record<string, string | null> };
  WorkSubmitted: { submission_id: string; agent_id: string; commit: string; message: string };
  MergeConflictDetected: { submission_id: string; agent_id: string; entities: string[] };
  ResolverFinished: { submission_id: string; resolved: boolean };
  VerificationFinished: { submission_id: string; agent_id?: string; passed: boolean; duration_ms: number };
  MergeAccepted: { submission_id: string; agent_id: string; commit: string; target_branch: string };
  MergeRejected: { submission_id: string; agent_id: string; reason: string; details: string };
  EngineError: { source: string; message: string };
  AgentIncomplete: { agent_id: string; reason: string };
  ClaimWaiting: { agent_id: string; entity_id: string; holders: string[]; position: number };
  ClaimWaitEnded: { agent_id: string; entity_id: string; outcome: WaitOutcome; waited_ms: number };
  ClaimReleaseDeferred: { agent_id: string; entity_id: string; waiting: string[] };
  DeadlockDetected: { agent_id: string; entity_id: string; cycle: string[] };
  CoordinationStarted: { case_id: string; agents: string[]; requests: string[] };
  CoordinationDecided: {
    case_id: string;
    decided_by: string;
    summary: string;
    messages: Record<string, string>;
    releases: string[];
    grants: string[];
  };
  CoordinatorMessageDelivered: { agent_id: string; call_id: string; case_id: string };
}
