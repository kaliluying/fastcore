import { request } from "@/utils/http";
import { readSse } from "@/utils/http/sse";

const API_PATH = "/ai/chat";

/** 会话分页列表查询（列表接口） */
export interface ChatSessionListQuery extends PageQuery {
  title?: string;
  created_at?: string[];
  updated_at?: string[];
}

export const AiChatAPI = {
  async stream(
    body: Record<string, unknown>,
    signal: AbortSignal,
    onData: (data: string) => void,
    onOpen: () => void
  ) {
    const response = await request<ReadableStream<Uint8Array>>({
      url: `${API_PATH}/stream`,
      method: "post",
      data: body,
      adapter: "fetch",
      responseType: "stream",
      timeout: 0,
      signal,
      showSuccessMessage: false,
      showErrorMessage: false,
    });
    if (!String(response.headers["content-type"]).includes("text/event-stream")) {
      await response.data.cancel();
      throw new Error("服务器未返回对话事件流");
    }
    if (signal.aborted) {
      await response.data.cancel();
      throw new DOMException("请求已取消", "AbortError");
    }
    onOpen();
    await readSse(response.data, onData);
  },
  listAgentRuns(limit = 20, signal?: AbortSignal) {
    return request<ApiResponse<ChatAgentRun[]>>({
      url: `${API_PATH}/agent-runs`,
      method: "get",
      params: { limit },
      signal,
      showErrorMessage: false,
    });
  },
  getAgentRun(runId: string, afterSeq = 0, signal?: AbortSignal) {
    return request<ApiResponse<ChatAgentRun>>({
      url: `${API_PATH}/agent-runs/${encodeURIComponent(runId)}`,
      method: "get",
      params: { after_seq: afterSeq },
      signal,
      showErrorMessage: false,
    });
  },
  async streamAgentRun(
    runId: string,
    afterSeq: number,
    signal: AbortSignal,
    onData: (data: string) => void,
    onOpen?: () => void
  ) {
    const response = await request<ReadableStream<Uint8Array>>({
      url: `${API_PATH}/agent-runs/${encodeURIComponent(runId)}/stream`,
      method: "get",
      params: { after_seq: afterSeq },
      adapter: "fetch",
      responseType: "stream",
      timeout: 0,
      signal,
      showSuccessMessage: false,
      showErrorMessage: false,
    });
    if (!String(response.headers["content-type"]).includes("text/event-stream")) {
      await response.data.cancel();
      throw new Error("服务器未返回任务事件流");
    }
    if (signal.aborted) {
      await response.data.cancel();
      throw new DOMException("请求已取消", "AbortError");
    }
    onOpen?.();
    await readSse(response.data, onData);
  },
  decideAgentApproval(runId: string, approvalId: string, decision: ChatAgentApprovalDecision) {
    return request<ApiResponse<ChatAgentApprovalResult>>({
      url: `${API_PATH}/agent-runs/${encodeURIComponent(runId)}/approvals/${encodeURIComponent(approvalId)}`,
      method: "post",
      data: { decision },
      showSuccessMessage: false,
      showErrorMessage: false,
    });
  },
  cancelAgentRun(runId: string) {
    return request<ApiResponse<ChatAgentRun>>({
      url: `${API_PATH}/agent-runs/${encodeURIComponent(runId)}/cancel`,
      method: "post",
      showSuccessMessage: false,
      showErrorMessage: false,
    });
  },
  getRuntimeLogStatus() {
    return request<ApiResponse<{ can_query: boolean; enabled: boolean }>>({
      url: `${API_PATH}/runtime-logs/status`,
      method: "get",
      showSuccessMessage: false,
    });
  },
  parseAttachment(body: FormData) {
    return request<
      ApiResponse<{ name: string; size: number; type: string; content: string; truncated: boolean }>
    >({
      url: `${API_PATH}/attachment`,
      method: "post",
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 60000,
      showSuccessMessage: false,
    });
  },
  getSessionList(query: ChatSessionListQuery) {
    return request<ApiResponse<PageResult<ChatSession>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  createSession(body: { title: string }) {
    return request<ApiResponse<ChatSession>>({
      url: `${API_PATH}/create`,
      method: "post",
      data: body,
    });
  },

  updateSession(id: string, body: { title: string }) {
    return request<ApiResponse<ChatSession>>({
      url: `${API_PATH}/update/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteSession(body: string[]) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete`,
      method: "delete",
      data: body,
    });
  },

  chat(body: {
    message: string;
    session_id?: string | null;
    knowledge_base_ids?: number[];
    log_context_id?: string | null;
    use_runtime_logs?: boolean | null;
    allow_write_tools?: boolean;
  }) {
    return request<ApiResponse<AiChatResponse>>({
      url: `${API_PATH}/ai-chat`,
      method: "post",
      data: body,
    });
  },

  getSessionDetail(sessionId: string) {
    return request<ApiResponse<ChatSessionDetail>>({
      url: `${API_PATH}/detail/${sessionId}`,
      method: "get",
    });
  },

  getUsage() {
    return request<ApiResponse<AiUsageSummary>>({ url: `${API_PATH}/usage`, method: "get" });
  },

  getAdminUsage(userId?: number, day?: string) {
    return request<ApiResponse<AiUsageSummary>>({
      url: `${API_PATH}/usage/admin`,
      method: "get",
      params: { user_id: userId, day },
    });
  },

  updateUsageQuota(userId: number, dailyLimit: number | null) {
    return request<ApiResponse<AiUsageSummary>>({
      url: `${API_PATH}/usage/quota/${userId}`,
      method: "put",
      data: { daily_limit: dailyLimit },
    });
  },

  checkModelCapabilities(body: AiModelConfigUpdate) {
    return request<ApiResponse<AiModelCapabilityCheck>>({
      url: `${API_PATH}/model-config/check`,
      method: "post",
      data: body,
      timeout: 70_000,
    });
  },

  getModelConfig() {
    return request<ApiResponse<AiModelConfig>>({
      url: `${API_PATH}/model-config`,
      method: "get",
    });
  },

  updateModelConfig(body: AiModelConfigUpdate) {
    return request<ApiResponse<AiModelConfig>>({
      url: `${API_PATH}/model-config`,
      method: "put",
      data: body,
    });
  },

  updateEmbeddingModelConfig(body: AiEmbeddingModelConfigUpdate) {
    return request<ApiResponse<AiModelConfig>>({
      url: `${API_PATH}/model-config/embedding`,
      method: "put",
      data: body,
    });
  },

  checkEmbeddingModel(body: AiEmbeddingModelConfigUpdate) {
    return request<ApiResponse<AiEmbeddingModelCheck>>({
      url: `${API_PATH}/model-config/embedding/check`,
      method: "post",
      data: body,
      timeout: 70_000,
    });
  },

  listProviderModels(body: AiModelListRequest) {
    return request<ApiResponse<string[]>>({
      url: `${API_PATH}/model-config/models`,
      method: "post",
      data: body,
      showSuccessMessage: false,
    });
  },
};

export default AiChatAPI;

export interface ChatCitation {
  id: string;
  title: string;
  snippet?: string;
  source?: string;
  knowledge_base_id?: number;
  document_id?: number;
  chunk_index?: number;
  chunk_id?: string;
  score?: number;
  distance?: number;
  rrf_score?: number;
}

export type ChatAgentRunStatus =
  "pending" | "running" | "awaiting_approval" | "succeeded" | "failed" | "cancelled";

export type ChatAgentApprovalDecision = "approve" | "reject";

export interface ChatAgentEvent {
  seq: number;
  type: string;
  message: string;
  data: Record<string, unknown>;
  created_at: string;
}

export interface ChatAgentApprovalRecord {
  approval_id: string;
  call_id: string;
  tool_name: string;
  status: "pending" | "executed" | "rejected" | "cancelled";
  preview: Record<string, unknown>;
  created_at: string;
  decided_at: string | null;
}

export interface ChatAgentRun {
  run_id: string;
  chat_session_id?: string | null;
  chat_run_id?: string | null;
  langsmith_run_id?: string | null;
  mode?: string;
  goal: string;
  status: ChatAgentRunStatus;
  created_at: string;
  updated_at: string;
  result: string | null;
  error: string | null;
  knowledge_base_ids: number[];
  use_runtime_logs: boolean;
  model_calls: number;
  tool_calls: number;
  attempts?: number;
  last_seq: number;
  citations: ChatCitation[];
  events: ChatAgentEvent[];
  approvals?: ChatAgentApprovalRecord[];
  access_denied?: boolean;
  access_denied_reason?: string | null;
}

export interface ChatAgentApprovalResult {
  approval_id: string;
  status: "pending" | "executed" | "rejected" | "cancelled";
  run_status: ChatAgentRunStatus;
}

export interface ChatRunMessage {
  role?: string;
  content?: string;
  citations?: unknown[];
  agent_run_id?: string;
  agent_status?: ChatAgentRunStatus;
  agent_run?: ChatAgentRun | null;
  agent_access_denied?: boolean;
  agent_access_denied_reason?: string | null;
  [key: string]: unknown;
}

export interface ChatRun {
  id?: string;
  run_id?: string;
  agent_run_id?: string | null;
  agent_status?: ChatAgentRunStatus;
  contains_runtime_logs?: boolean;
  agent_run?: ChatAgentRun | null;
  messages?: ChatRunMessage[];
  [key: string]: unknown;
}

export interface ChatSessionMessage {
  id: string;
  role: string;
  content: string;
  created_time: string | null;
}

export interface ChatSession {
  session_id: string;
  agent_id: string | null;
  team_id: string | null;
  team_name: string | null;
  workflow_id: string | null;
  user_id: string | null;
  session_data: (Record<string, unknown> & { session_name?: string }) | null;
  session_type?: string | null;
  agent_data: Record<string, unknown> | null;
  team_data: Record<string, unknown> | null;
  workflow_data: Record<string, unknown> | null;
  metadata: Record<string, unknown> | null;
  runs: ChatRun[] | null;
  summary: Record<string, unknown> | null;
  created_at: number | null;
  updated_at: number | null;

  id: string;
  title: string | null;
  created_time: string | null;
  updated_time: string | null;
  message_count: number;
  messages: ChatSessionMessage[];
  has_pending_approval?: boolean;
}

export interface SessionGroup {
  id: string;
  title: string;
  sessions: ChatSession[];
}

export interface AiChatResponse {
  response: string;
  session_id: string;
  function_calls: Array<{
    name: string;
    arguments: Record<string, unknown>;
  }> | null;
  action: Record<string, unknown> | null;
  log_context_id?: string | null;
  agent_run_id?: string | null;
  status?: string | null;
}

export interface ChatSessionDetail {
  session_id: string;
  agent_id: string | null;
  team_id: string | null;
  team_name: string | null;
  workflow_id: string | null;
  user_id: string | null;
  session_data: (Record<string, unknown> & { session_name?: string }) | null;
  session_type?: string | null;
  agent_data: Record<string, unknown> | null;
  team_data: Record<string, unknown> | null;
  workflow_data: Record<string, unknown> | null;
  metadata: Record<string, unknown> | null;
  runs: ChatRun[] | null;
  summary: Record<string, unknown> | null;
  created_at: number | null;
  updated_at: number | null;

  id: string;
  title: string | null;
  created_time: string | null;
  updated_time: string | null;
  message_count: number;
  messages: ChatSessionMessage[];
  has_pending_approval?: boolean;
}

export interface AiModelConfig {
  chat_protocol: ChatProtocol;
  openai_base_url: string;
  openai_model: string;
  openai_embedding_model: string;
  embedding_provider: string;
  local_embedding_model: string;
  openai_api_key_configured: boolean;
  embedding_base_url?: string;
  embedding_api_key_configured?: boolean;
  chroma_persist_dir: string;
  chroma_collection_name: string;
}

export type ChatProtocol = "openai" | "openai_responses" | "anthropic";
export type EmbeddingProvider = "local" | "openai";

export interface AiModelListRequest {
  chat_protocol: ChatProtocol;
  openai_base_url: string;
  openai_api_key?: string;
  scope?: "chat" | "embedding";
}

export interface AiModelConfigUpdate {
  chat_protocol: ChatProtocol;
  openai_base_url: string;
  openai_model: string;
  openai_api_key?: string;
}

export interface AiEmbeddingModelConfigUpdate {
  embedding_provider: EmbeddingProvider;
  local_embedding_model?: string;
  embedding_base_url?: string;
  openai_embedding_model?: string;
  embedding_api_key?: string;
}

export interface AiEmbeddingModelCheck {
  provider: string;
  model: string;
  status: "passed" | "failed";
  dimensions: number | null;
  latency_ms: number;
  message: string;
}

export interface AiUsageSummary {
  user_id: number;
  day: string;
  timezone: string;
  calls: number;
  daily_limit: number | null;
  remaining: number | null;
  users?: { id: number; username: string }[];
  items: {
    model: string;
    protocol: string;
    purpose: string;
    status: string;
    calls: number;
    input_tokens: number | null;
    output_tokens: number | null;
    total_tokens: number | null;
    known_usage_calls: number;
    latency_ms: number | null;
  }[];
}

export interface AiModelCapabilityCheck {
  protocol: string;
  model: string;
  results: {
    capability: "complete" | "stream" | "tools";
    status: "passed" | "failed";
    message: string;
    latency_ms: number;
  }[];
}
