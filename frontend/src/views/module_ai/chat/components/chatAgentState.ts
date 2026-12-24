import type {
  ChatAgentEvent,
  ChatAgentRun,
  ChatAgentRunStatus,
  ChatCitation,
} from "@/api/module_ai/chat";
import type { ChatMessage, RuntimeLogQuery, RuntimeLogResult } from "../types";
import {
  agentTimeline,
  type AgentAnalysisCard,
  type AgentApprovalCard,
  type AgentToolCard,
} from "./diagnosticAgentTimeline";

const VALID_RUN_STATUSES = new Set<ChatAgentRunStatus>([
  "pending",
  "running",
  "awaiting_approval",
  "succeeded",
  "failed",
  "cancelled",
]);

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isAgentRunStatus(value: unknown): value is ChatAgentRunStatus {
  return typeof value === "string" && VALID_RUN_STATUSES.has(value as ChatAgentRunStatus);
}

export function toChatCitations(value: unknown): ChatCitation[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is ChatCitation =>
      isRecord(item) && typeof (item as Partial<ChatCitation>).title === "string"
  );
}

export function deriveAgentCards(
  events: ChatAgentEvent[],
  status: ChatAgentRunStatus,
  updatedAt?: string
): {
  toolCards: AgentToolCard[];
  analysisCards: AgentAnalysisCard[];
  approvals: AgentApprovalCard[];
} {
  const timeline = agentTimeline({
    events,
    status,
    updated_at: updatedAt || new Date().toISOString(),
  });
  const toolCards: AgentToolCard[] = [];
  const analysisCards: AgentAnalysisCard[] = [];
  const approvals: AgentApprovalCard[] = [];
  for (const item of timeline) {
    if (item.kind === "tool") toolCards.push(item);
    else if (item.kind === "analysis") analysisCards.push(item);
    else if (item.kind === "approval") approvals.push(item);
  }
  return { toolCards, analysisCards, approvals };
}

function refreshDerivedCards(message: ChatMessage): void {
  const status: ChatAgentRunStatus = message.agentStatus || "running";
  const events = message.agentEvents || [];
  const derived = deriveAgentCards(events, status, message.agentUpdatedAt);
  message.toolCards = derived.toolCards;
  message.analysisCards = derived.analysisCards;
  message.approvals = derived.approvals;
}

export function upsertAgentEvent(message: ChatMessage, incoming: ChatAgentEvent): void {
  const existing = message.agentEvents || [];
  const bySeq = new Map<number, ChatAgentEvent>();
  for (const ev of existing) {
    bySeq.set(ev.seq, ev);
  }
  bySeq.set(incoming.seq, incoming);
  const merged = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  message.agentEvents = merged;
  message.agentLastSeq = Math.max(message.agentLastSeq || 0, incoming.seq);
  if (incoming.created_at) {
    message.agentUpdatedAt = incoming.created_at;
  }
  refreshDerivedCards(message);
}

function nextSyntheticSeq(message: ChatMessage): number {
  return (message.agentLastSeq || 0) + 1;
}

function toAgentEvent(
  message: ChatMessage,
  raw: Record<string, unknown>,
  type: string
): ChatAgentEvent {
  const seq =
    typeof raw.seq === "number" && Number.isInteger(raw.seq) && raw.seq > 0
      ? raw.seq
      : nextSyntheticSeq(message);
  const rawData = isRecord(raw.data) ? { ...raw.data } : {};
  if (type === "approval_resolved" && typeof raw.status === "string" && !rawData.status) {
    rawData.status = raw.status;
  }
  const normalizedType =
    type === "approval_resolved" && typeof raw.event_type === "string" ? raw.event_type : type;
  return {
    seq,
    type: normalizedType,
    message: typeof raw.message === "string" ? raw.message : "",
    data: rawData,
    created_at:
      typeof raw.created_at === "string" && raw.created_at
        ? raw.created_at
        : new Date().toISOString(),
  };
}

export function applyAgentSseEvent(message: ChatMessage, event: Record<string, unknown>): void {
  const type = typeof event.type === "string" ? event.type : "";
  if (typeof event.agent_run_id === "string" && event.agent_run_id) {
    message.agentRunId = event.agent_run_id;
  }

  if (type === "agent_run") {
    if (isAgentRunStatus(event.status)) {
      message.agentStatus = event.status;
    } else if (!message.agentStatus) {
      message.agentStatus = "running";
    }
    return;
  }

  if (type === "tool_started" || type === "tool_completed" || type === "analysis") {
    message.agentStatus = "running";
    upsertAgentEvent(message, toAgentEvent(message, event, type));
    return;
  }

  if (type === "approval_required") {
    message.agentStatus = "awaiting_approval";
    message.approvalError = undefined;
    message.approvalConflict = false;
    upsertAgentEvent(message, toAgentEvent(message, event, "approval_required"));
    return;
  }

  if (
    type === "approval_resolved" ||
    type === "approval_approved" ||
    type === "approval_rejected" ||
    type === "approval_executed"
  ) {
    message.agentStatus = "running";
    message.approvalError = undefined;
    message.approvalConflict = false;
    upsertAgentEvent(message, toAgentEvent(message, event, type));
    return;
  }

  if (type === "chunk" && typeof event.content === "string") {
    const incomingCall =
      typeof event.model_call === "number" && Number.isInteger(event.model_call)
        ? event.model_call
        : undefined;
    if (
      incomingCall !== undefined &&
      message.chunkModelCall !== undefined &&
      incomingCall !== message.chunkModelCall
    ) {
      message.content = event.content;
    } else {
      message.content += event.content;
    }
    if (incomingCall !== undefined) {
      message.chunkModelCall = incomingCall;
    }
    return;
  }

  if (type === "citations") {
    message.citations = toChatCitations(event.citations);
    return;
  }

  if (type === "done") {
    if (typeof event.last_seq === "number" && Number.isInteger(event.last_seq)) {
      message.agentLastSeq = Math.max(message.agentLastSeq || 0, event.last_seq);
    }
    const doneStatus = isAgentRunStatus(event.status) ? event.status : "succeeded";
    if (message.agentRunId || doneStatus === "awaiting_approval") {
      message.agentStatus = doneStatus;
      message.agentUpdatedAt = new Date().toISOString();
    }
    if (doneStatus === "succeeded" && typeof event.result === "string" && event.result.trim()) {
      message.content = event.result;
    }
    if (Array.isArray(event.citations) && event.citations.length > 0) {
      message.citations = toChatCitations(event.citations);
    }
    if (message.agentEvents?.length) {
      refreshDerivedCards(message);
    }
    return;
  }

  if (type === "cancelled") {
    if (message.agentRunId) {
      message.agentStatus = "cancelled";
      message.agentUpdatedAt = new Date().toISOString();
      refreshDerivedCards(message);
    }
    return;
  }

  if (type === "error" && message.agentRunId) {
    message.agentStatus = "failed";
    message.agentUpdatedAt = new Date().toISOString();
    refreshDerivedCards(message);
  }
}

export function hydrateMessageFromAgentRun(message: ChatMessage, agentRun: ChatAgentRun): void {
  message.agentRunId = agentRun.run_id;
  message.agentStatus = agentRun.status;
  message.agentLastSeq = agentRun.last_seq;
  message.agentUpdatedAt = agentRun.updated_at;
  message.agentAccessDenied = Boolean(agentRun.access_denied);
  message.agentAccessDeniedReason = agentRun.access_denied_reason || undefined;

  if (agentRun.access_denied) {
    message.content = "";
    message.citations = [];
    message.agentEvents = [];
    message.toolCards = [];
    message.analysisCards = [];
    message.approvals = [];
    return;
  }

  message.agentEvents = Array.isArray(agentRun.events) ? [...agentRun.events] : [];
  if (agentRun.result && !message.content) {
    message.content = agentRun.result;
  }
  if (
    Array.isArray(agentRun.citations) &&
    agentRun.citations.length &&
    !message.citations?.length
  ) {
    message.citations = toChatCitations(agentRun.citations);
  }
  if (agentRun.status === "failed" && agentRun.error && !message.error) {
    message.error = agentRun.error;
  }
  refreshDerivedCards(message);
}

export function toRuntimeLogResult(raw: Record<string, unknown>): RuntimeLogResult {
  const rawQuery = isRecord(raw.query) ? raw.query : undefined;
  const query: RuntimeLogQuery | undefined = rawQuery
    ? {
        minutes: typeof rawQuery.minutes === "number" ? rawQuery.minutes : 60,
        levels: Array.isArray(rawQuery.levels)
          ? rawQuery.levels.filter(
              (item): item is RuntimeLogQuery["levels"][number] =>
                typeof item === "string" &&
                ["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"].includes(item)
            )
          : [],
        keyword: typeof rawQuery.keyword === "string" ? rawQuery.keyword : "",
        correlation_id: typeof rawQuery.correlation_id === "string" ? rawQuery.correlation_id : "",
      }
    : undefined;
  return {
    start_time: typeof raw.start_time === "string" ? raw.start_time : "",
    end_time: typeof raw.end_time === "string" ? raw.end_time : "",
    returned_count: typeof raw.returned_count === "number" ? raw.returned_count : 0,
    matched_count: typeof raw.matched_count === "number" ? raw.matched_count : 0,
    truncated: Boolean(raw.truncated),
    notice: typeof raw.notice === "string" ? raw.notice : "",
    scanned_files: Array.isArray(raw.scanned_files)
      ? raw.scanned_files.filter((item): item is string => typeof item === "string")
      : undefined,
    query,
    query_index: typeof raw.query_index === "number" ? raw.query_index : undefined,
  };
}

export function hasMessagePendingApproval(message: ChatMessage): boolean {
  if (message.type !== "assistant" || message.agentAccessDenied) return false;
  if (message.agentStatus === "awaiting_approval") return true;
  if (message.agentStatus && ["succeeded", "failed", "cancelled"].includes(message.agentStatus)) {
    return false;
  }
  return Boolean(message.approvals?.some((card) => card.status === "pending"));
}
