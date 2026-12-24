<template>
  <div ref="chatWorkspaceRef" class="chat-workspace" :style="{ height: workspaceHeight }">
    <ElSplitter class="main-chat" :lazy="true">
      <ElSplitterPanel
        v-if="!isMobileViewport"
        v-model:size="sidebarPanelSize"
        :min="64"
        :max="400"
        :aria-label="t('ai.chatPage.sessionListAria')"
        class="chat-split-panel sidebar-panel"
        :class="{ collapsed: isSidebarCollapsed }"
      >
        <FaSidebar
          ref="sidebarRef"
          :current-session-id="currentSessionId"
          :is-collapsed="isSidebarCollapsed"
          @select-session="handleSelectSession"
          @new-session="handleNewSession"
          @delete-session="handleDeleteSession"
        />
      </ElSplitterPanel>
      <ElSplitterPanel :min="isMobileViewport ? 0 : 360" class="chat-split-panel center-panel">
        <ElContainer :aria-label="t('ai.chatPage.chatContentAria')" class="chat-container">
          <ElHeader class="chat-header">
            <FaChatNavbar
              :message-count="messages.length"
              :is-sidebar-collapsed="isSidebarCollapsed"
              :knowledge-bases="knowledgeBases"
              v-model:knowledge-base-ids="selectedKnowledgeBaseIds"
              @clear-chat="handleClearChat"
              @toggle-sidebar="toggleSidebar"
              @show-evidence="isEvidenceDrawerOpen = true"
              @show-usage="usageOpen = true"
            >
              <ElButton text @click="diagnosticAgentOpen = true">{{
                t("ai.chatPage.diagnosticAgentBtn")
              }}</ElButton>
            </FaChatNavbar>
          </ElHeader>
          <ElMain class="chat-main" :aria-busy="switchingSession">
            <p v-if="switchingSession" class="builtin-tool-notice" role="status">
              {{ t("ai.chatPage.loadingConversation") }}
            </p>
            <FaAsyncState
              v-else-if="restoreRequired"
              state="error"
              :title="t('ai.chatPage.restoreFailedTitle')"
              :description="t('ai.chatPage.restoreFailedDesc')"
            >
              <template #action>
                <ElButton @click="restoreSession">{{
                  t("ai.chatPage.retryLoadConversation")
                }}</ElButton>
              </template>
            </FaAsyncState>
            <FaChatMessages
              v-show="!switchingSession && !restoreRequired"
              ref="chatMessagesRef"
              :messages="messages"
              :error="error"
              @prompt-click="handleSendMessage"
              @error-close="error = ''"
              @retry="retryMessage"
              @show-citations="showCitations"
              @select-citation="selectedCitation = $event"
              @decide-approval="handleDecideApproval"
              @cancel-agent-run="handleCancelAgentRun"
            />
          </ElMain>
          <ElFooter class="chat-footer">
            <div v-if="sending || processStage === 'error'" class="request-progress">
              <FaAiProcessStatus :stage="processStage" :elapsed-seconds="elapsedSeconds" />
            </div>
            <p
              v-if="
                logAvailability === 'enabled' &&
                (currentLogContextId || (sending && toolQueryIndex))
              "
              class="builtin-tool-notice"
            >
              <FaSvgIcon icon="ri:terminal-box-line" />
              <span v-if="currentLogContextId && !sending">
                {{ t("ai.chatPage.logFollowupActive") }}
              </span>
              <span v-else-if="sending && toolQueryIndex">
                {{ t("ai.chatPage.queryingRuntimeLogs", { index: toolQueryIndex }) }}
              </span>
              <ElButton
                v-if="currentLogContextId"
                link
                :disabled="sending"
                @click="currentLogContextId = null"
              >
                {{ t("ai.chatPage.endLogFollowup") }}
              </ElButton>
            </p>
            <p v-else-if="logAvailability === 'error'" class="builtin-tool-notice">
              {{ t("ai.chatPage.logServiceError") }}
              <ElButton link @click="loadRuntimeLogStatus">{{ t("ai.common.retry") }}</ElButton>
            </p>
            <FaChatInput
              ref="chatInputRef"
              :disabled="switchingSession || restoreRequired"
              :sending="sending"
              :blocked-reason="hasPendingApproval ? t('ai.chatPage.pendingApprovalBlocked') : ''"
              @send="handleSendMessage"
              @stop="stopGeneration"
            />
          </ElFooter>
        </ElContainer>
      </ElSplitterPanel>
      <ElSplitterPanel
        v-if="!isCompactViewport && isEvidenceDrawerOpen"
        v-model:size="evidencePanelSize"
        :min="200"
        :max="420"
        :aria-label="t('ai.chatPage.evidenceAria')"
        class="chat-split-panel evidence-panel"
      >
        <div class="evidence-heading">
          <strong>{{ t("ai.chatPage.evidenceTitle") }}</strong>
          <ElButton
            text
            :aria-label="t('ai.chatPage.closeEvidenceAria')"
            @click="isEvidenceDrawerOpen = false"
            >{{ t("ai.common.close") }}</ElButton
          >
        </div>
        <FaRuntimeLogReport :results="activeLogResults" />
        <p v-if="!activeCitations.length && !activeLogResults.length" class="evidence-empty">
          {{ t("ai.chatPage.evidenceEmpty") }}
        </p>
        <FaCitationList :citations="activeCitations" @select="selectedCitation = $event" />
      </ElSplitterPanel>
    </ElSplitter>
    <FaDiagnosticAgent v-model="diagnosticAgentOpen" />
    <ElDrawer
      v-model="usageOpen"
      append-to-body
      :title="t('ai.chatPage.usageDrawerTitle')"
      size="min(92vw, 720px)"
    >
      <UsagePanel v-if="usageOpen" />
    </ElDrawer>
    <!-- 移动端会话抽屉（≤768px 时使用） -->
    <ElDrawer
      v-model="isMobileDrawerOpen"
      append-to-body
      :title="t('ai.chatPage.sessionListAria')"
      direction="ltr"
      size="260px"
    >
      <FaSidebar
        ref="mobileSidebarRef"
        :current-session-id="currentSessionId"
        :is-collapsed="false"
        @select-session="handleSelectSession"
        @new-session="handleNewSession"
        @delete-session="handleDeleteSession"
      />
    </ElDrawer>
    <ElDrawer
      append-to-body
      :model-value="isCompactViewport && isEvidenceDrawerOpen"
      :title="t('ai.chatPage.evidenceTitle')"
      size="min(90vw, 380px)"
      @update:model-value="isEvidenceDrawerOpen = $event"
    >
      <FaRuntimeLogReport :results="activeLogResults" />
      <p v-if="!activeCitations.length && !activeLogResults.length" class="evidence-empty">
        {{ t("ai.chatPage.evidenceEmpty") }}
      </p>
      <FaCitationList :citations="activeCitations" @select="selectedCitation = $event" />
    </ElDrawer>
    <ElDialog
      append-to-body
      :model-value="!!selectedCitation"
      :title="t('ai.chatPage.citationDialogTitle')"
      width="min(90vw, 640px)"
      @close="selectedCitation = null"
    >
      <h3>{{ selectedCitation?.title }}</h3>
      <p class="citation-preview">
        {{ selectedCitation?.snippet || t("ai.chatPage.citationNoSnippet") }}
      </p>
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
defineOptions({
  name: "Chat",
  inheritAttrs: false,
});

import { ref, computed, watch, onMounted, onUnmounted, onActivated, onDeactivated } from "vue";
import {
  useElementBounding,
  useIntervalFn,
  useMediaQuery,
  useSessionStorage,
  useWindowSize,
} from "@vueuse/core";
import { ElMessage, ElMessageBox } from "element-plus";
import { Auth } from "@/utils/auth";
import { isHttpError } from "@/utils/http";
import type { ChatAgentApprovalDecision, ChatSession } from "@/api/module_ai/chat";
import AiChatAPI from "@/api/module_ai/chat";
import KnowledgeAPI, { type KnowledgeBase } from "@/api/module_ai/knowledge";
import QualityAPI from "@/api/module_ai/quality";
import UsagePanel from "@/views/module_ai/model-config/UsagePanel.vue";
import type { ChatMessage, ChatCitation, ChatProcessStage, UploadedFile } from "./types";
import {
  applyAgentSseEvent,
  hasMessagePendingApproval,
  hydrateMessageFromAgentRun,
  isRecord,
  toChatCitations,
  toRuntimeLogResult,
} from "./components/chatAgentState";
import FaRuntimeLogReport from "./components/FaRuntimeLogReport.vue";
import FaDiagnosticAgent from "./components/FaDiagnosticAgent.vue";
import FaSidebar from "./components/FaSidebar.vue";
import FaChatNavbar from "./components/FaChatNavbar.vue";
import FaChatMessages from "./components/FaChatMessages.vue";
import FaChatInput from "./components/FaChatInput.vue";
import FaAiProcessStatus from "@/views/module_ai/components/FaAiProcessStatus.vue";
import FaCitationList from "@/views/module_ai/components/FaCitationList.vue";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { t } from "@/locales";

// 状态
const messages = ref<ChatMessage[]>([]);
const usageOpen = ref(false);
const diagnosticAgentOpen = ref(false);
const sending = ref(false);
const error = ref("");
const currentSessionId = ref<string | null>(null);
const loginSession = Auth.getSessionKey();
const isCurrentLogin = () => loginSession === Auth.getSessionKey();
// 只保留当前标签页的会话定位；正文始终经后端鉴权后读取。
const savedSession = useSessionStorage(
  "ai-chat-active-session",
  { login: "", sessionId: "" },
  { writeDefaults: false }
);
const restoreRequired = ref(false);
const setCurrentSession = (sessionId: string | null) => {
  currentSessionId.value = sessionId;
  savedSession.value = { login: loginSession, sessionId: sessionId || "" };
};
const currentLogContextId = ref<string | null>(null);
const sessionHasPendingApproval = ref(false);
const hasPendingApproval = computed(
  () =>
    sessionHasPendingApproval.value ||
    messages.value.some((message) => hasMessagePendingApproval(message))
);
const switchingSession = ref(false);
const isSidebarCollapsed = ref(false);
const sidebarPanelSize = ref<number | string>(220);
const evidencePanelSize = ref<number | string>(260);
const knowledgeBases = ref<KnowledgeBase[]>([]);
const selectedKnowledgeBaseIds = ref<number[]>([]);
const logAvailability = ref<"hidden" | "enabled" | "error">("hidden");
const toolQueryIndex = ref(0);
let runtimeLogStatusRequest = 0;

// 响应式引用
const chatMessagesRef = ref<{ scrollToBottom: () => void }>();
const sidebarRef = ref<{ loadSessions: () => void }>();
const mobileSidebarRef = ref<{ loadSessions: () => void }>();
const chatInputRef = ref<{ clearDraft: (sentMessage: string) => void }>();

// 回答依据面板
const evidenceMessageId = ref<string | null>(null);
const activeCitations = computed(
  () => messages.value.find((message) => message.id === evidenceMessageId.value)?.citations || []
);
const selectedCitation = ref<ChatCitation | null>(null);
const activeLogResults = computed(
  () => messages.value.find((message) => message.id === evidenceMessageId.value)?.logResults || []
);
const isEvidenceDrawerOpen = ref(false);
const processStage = ref<ChatProcessStage>("idle");
const elapsedSeconds = ref(0);
let requestStartedAt = 0;
const { pause: pauseElapsed, resume: resumeElapsed } = useIntervalFn(
  () => {
    elapsedSeconds.value = Math.floor((Date.now() - requestStartedAt) / 1000);
  },
  1000,
  { immediate: false }
);
watch(
  sending,
  (active) => {
    if (active) {
      requestStartedAt = Date.now();
      elapsedSeconds.value = 0;
      resumeElapsed();
    } else {
      pauseElapsed();
    }
  },
  { flush: "sync" }
);
const isCompactViewport = useMediaQuery("(max-width: 1024px)");
const chatWorkspaceRef = ref<HTMLElement>();
const { top: chatTop } = useElementBounding(chatWorkspaceRef);
const { height: viewportHeight } = useWindowSize();
const workspaceHeight = computed(
  () => `${Math.max(280, viewportHeight.value - Math.max(0, chatTop.value) - 12)}px`
);
let activeRequest: { id: string; messageId: string; isResume?: boolean } | null = null;
let sendGeneration = 0;
let selectionGeneration = 0;
let pendingSelectionId: string | null = null;

// 移动端抽屉
const isMobileDrawerOpen = ref(false);
const isMobileViewport = useMediaQuery("(max-width: 768px)");

let streamController: AbortController | null = null;

// ============ 消息处理 ============
const applyStreamPayload = (message: ChatMessage, event: Record<string, unknown>) => {
  const type = typeof event.type === "string" ? event.type : "";
  if (
    type === "stage" &&
    typeof event.stage === "string" &&
    ["routing", "querying_logs", "analyzing", "retrieving", "reranking", "generating"].includes(
      event.stage
    )
  ) {
    processStage.value = event.stage as ChatProcessStage;
  }

  if (type === "log_result") {
    const parsedResult = toRuntimeLogResult(event);
    message.logResults = [
      ...(message.logResults || []).filter(
        (result) => result.query_index !== parsedResult.query_index
      ),
      parsedResult,
    ];
  }
  if (type === "tool_call" && event.name === "query_runtime_logs") {
    toolQueryIndex.value = typeof event.query_index === "number" ? event.query_index : 0;
  }

  applyAgentSseEvent(message, event);

  if (type === "approval_required") {
    sessionHasPendingApproval.value = true;
  }
  if (type === "warning" && typeof event.message === "string") {
    message.warning = event.message;
  }
  if (type === "error") {
    message.errorCode = typeof event.error_code === "string" ? event.error_code : undefined;
    if (
      typeof event.retry_after === "number" &&
      Number.isInteger(event.retry_after) &&
      event.retry_after > 0
    ) {
      message.retryUntil = Date.now() + Math.min(event.retry_after, 60) * 1000;
    }
    if (
      event.error_code === "log_context_expired" &&
      message.request?.logContextId === currentLogContextId.value
    ) {
      currentLogContextId.value = null;
    }
    if (event.error_code === "pending_approval_required") {
      sessionHasPendingApproval.value = true;
    }
    failCurrentRequest(
      typeof event.message === "string" && event.message
        ? event.message
        : t("ai.chatPage.generateFailed")
    );
  }
  if (type === "done" || type === "cancelled") {
    const doneStatus = typeof event.status === "string" ? event.status : "succeeded";
    if (type === "done") {
      currentLogContextId.value =
        typeof event.log_context_id === "string" && event.log_context_id
          ? event.log_context_id
          : null;
      if (typeof event.session_id === "string" && event.session_id) {
        setCurrentSession(event.session_id);
        message.sessionId = event.session_id;
      }
      if (typeof event.run_id === "string" && event.run_id) {
        message.runId = event.run_id;
      }
      if (doneStatus === "awaiting_approval") {
        sessionHasPendingApproval.value = true;
      } else {
        sessionHasPendingApproval.value = false;
        let original = messages.value.find((item) => item.id === message.retryOf);
        while (original) {
          original.retriedMessageId = message.id;
          original = messages.value.find((item) => item.id === original?.retryOf);
        }
      }
    } else {
      sessionHasPendingApproval.value = false;
    }
    message.loading = false;
    message.stopped = type === "cancelled";
    sending.value = false;
    activeRequest = null;
    processStage.value =
      type === "done" && doneStatus !== "awaiting_approval" ? "complete" : "idle";
    if (type === "done") {
      sidebarRef.value?.loadSessions();
      mobileSidebarRef.value?.loadSessions();
    }
  }
  chatMessagesRef.value?.scrollToBottom();
};

const handleStreamMessage = (data: string) => {
  let parsed: unknown;
  try {
    parsed = JSON.parse(data);
  } catch {
    return;
  }
  if (!isRecord(parsed) || !activeRequest || !isCurrentLogin()) return;
  if (!activeRequest.isResume && parsed.request_id !== activeRequest.id) return;
  const message = messages.value.find((item) => item.id === activeRequest?.messageId);
  if (!message) return;
  applyStreamPayload(message, parsed);
};

const failCurrentRequest = (reason: string) => {
  sendGeneration += 1;
  const message = messages.value.find((item) => item.id === activeRequest?.messageId);
  if (message) {
    message.loading = false;
    message.error = reason;
  }
  activeRequest = null;
  sending.value = false;
  processStage.value = "error";
  error.value = reason;
};

const stopGeneration = () => {
  sendGeneration += 1;
  streamController?.abort();
  streamController = null;
  if (activeRequest) {
    const message = messages.value.find((item) => item.id === activeRequest?.messageId);
    if (message) {
      message.loading = false;
      message.stopped = true;
      if (
        message.agentRunId &&
        message.agentStatus &&
        ["pending", "running"].includes(message.agentStatus) &&
        typeof AiChatAPI.cancelAgentRun === "function"
      ) {
        void AiChatAPI.cancelAgentRun(message.agentRunId).catch(() => {});
        message.agentStatus = "cancelled";
      }
    }
  }
  activeRequest = null;
  sending.value = false;
  processStage.value = "idle";
};

const resumeAgentRunStream = async (message: ChatMessage, afterSeq: number) => {
  const runId = message.agentRunId;
  if (!runId || !isCurrentLogin() || typeof AiChatAPI.streamAgentRun !== "function") return;
  sending.value = true;
  error.value = "";
  const generation = ++sendGeneration;
  const resumeId = `resume-${runId}-${generateId()}`;
  message.loading = true;
  message.stopped = false;
  message.error = undefined;
  activeRequest = { id: resumeId, messageId: message.id, isResume: true };
  processStage.value = "analyzing";
  const controller = new AbortController();
  streamController = controller;
  try {
    await AiChatAPI.streamAgentRun(runId, afterSeq, controller.signal, handleStreamMessage);
    if (activeRequest?.id === resumeId) {
      failCurrentRequest(t("ai.chatPage.streamInterrupted"));
    }
  } catch (cause) {
    if (generation === sendGeneration && activeRequest?.id === resumeId) {
      failCurrentRequest(cause instanceof Error ? cause.message : t("ai.chatPage.sendFailed"));
    }
  } finally {
    if (generation === sendGeneration) streamController = null;
  }
};

const handleDecideApproval = async (
  messageId: string,
  approvalId: string,
  decision: ChatAgentApprovalDecision
) => {
  const message = messages.value.find((item) => item.id === messageId);
  if (!message?.agentRunId || !isCurrentLogin() || message.decidingApprovalId) return;
  if (decision === "approve" && message.approvalConflict) return;
  const runId = message.agentRunId;
  message.decidingApprovalId = approvalId;
  message.approvalError = undefined;
  message.approvalConflict = false;
  try {
    await AiChatAPI.decideAgentApproval(runId, approvalId, decision);
    if (!isCurrentLogin()) return;
    sessionHasPendingApproval.value = false;
    message.agentStatus = "running";
    message.decidingApprovalId = undefined;
    await resumeAgentRunStream(message, message.agentLastSeq || 0);
  } catch (cause) {
    if (!isCurrentLogin()) return;
    message.decidingApprovalId = undefined;
    message.approvalError =
      isHttpError(cause) && cause.message
        ? cause.message
        : t("ai.diagnosticAgent.approvalUnconfirmed");
    // 只有确定性的 4xx 业务拒绝才锁定批准，拒绝按钮保持可点击。
    const status = isHttpError(cause)
      ? (cause.data as { status_code?: number } | undefined)?.status_code
      : undefined;
    message.approvalConflict = typeof status === "number" && status >= 400 && status < 500;
  }
};

const handleCancelAgentRun = async (messageId: string) => {
  const message = messages.value.find((item) => item.id === messageId);
  if (!message?.agentRunId || !isCurrentLogin()) return;
  const runId = message.agentRunId;
  if (activeRequest?.messageId === messageId) {
    sendGeneration += 1;
    streamController?.abort();
    streamController = null;
    activeRequest = null;
    sending.value = false;
    processStage.value = "idle";
  }
  try {
    await AiChatAPI.cancelAgentRun(runId);
    applyAgentSseEvent(message, {
      type: "cancelled",
      agent_run_id: runId,
      message: t("ai.chatPage.agentCancelledNote"),
    });
    message.loading = false;
    message.stopped = true;
    message.approvalError = undefined;
    message.approvalConflict = false;
    sessionHasPendingApproval.value = false;
  } catch {
    ElMessage.error(t("ai.diagnosticAgent.cancelUnconfirmed"));
  }
};

const showCitations = (messageId: string) => {
  evidenceMessageId.value = messageId;
  isEvidenceDrawerOpen.value = true;
};

const retryMessage = (messageId: string) => {
  const message = messages.value.find((item) => item.id === messageId);
  if (
    message?.retriedMessageId ||
    message?.errorCode === "log_context_expired" ||
    (message?.retryUntil || 0) > Date.now()
  )
    return;
  const request = message?.request;
  if (request)
    void handleSendMessage(
      request.message,
      request.files,
      request.knowledgeBaseIds,
      false,
      request.logContextId || null,
      messageId
    );
};

/** 运行记录里的 citations 是后端 JSON，按 ChatCitation 形状收窄。 */
const toCitations = toChatCitations;

const addMessage = (type: "user" | "assistant", content: string, files?: UploadedFile[]) => {
  messages.value.push({
    id: generateId(),
    type,
    content,
    timestamp: Date.now(),
    thinkingCollapsed: type === "assistant",
    files,
  });
};

const generateId = () => {
  return Date.now().toString(36) + Math.random().toString(36).slice(2);
};

// ============ 发送消息 ============
const handleSendMessage = async (
  message: string,
  files?: UploadedFile[],
  baseIds = selectedKnowledgeBaseIds.value,
  clearInput = true,
  logContextId = currentLogContextId.value,
  retryOf?: string
) => {
  if (
    (!message.trim() && !files?.length) ||
    !isCurrentLogin() ||
    switchingSession.value ||
    restoreRequired.value ||
    sending.value ||
    files?.some((file) => file.status !== "ready")
  )
    return;
  if (hasPendingApproval.value) {
    ElMessage.warning(t("ai.chatPage.pendingApprovalBlocked"));
    return;
  }
  if (logContextId && (files?.length || baseIds.length)) {
    ElMessage.warning(t("ai.chatPage.logFollowupConflict"));
    return;
  }
  sending.value = true;
  toolQueryIndex.value = 0;
  error.value = "";
  const generation = ++sendGeneration;
  const knowledgeBaseIds = [...baseIds];
  const question = message.trim() || t("ai.chatPage.attachmentQuestionFallback");
  try {
    if (generation !== sendGeneration) return;
    const requestId = generateId();
    const assistantId = generateId();
    addMessage("user", question, files);
    messages.value.push({
      id: assistantId,
      type: "assistant",
      content: "",
      timestamp: Date.now(),
      loading: true,
      thinkingCollapsed: true,
      citations: [],
      request: { message: question, files, knowledgeBaseIds, logContextId },
      retryOf,
    });
    activeRequest = { id: requestId, messageId: assistantId };
    evidenceMessageId.value = assistantId;
    processStage.value = "preparing";
    const controller = new AbortController();
    streamController = controller;
    const body = {
      request_id: requestId,
      message: question,
      session_id: currentSessionId.value,
      log_context_id: logContextId,
      knowledge_base_ids: knowledgeBaseIds,
      files: files?.map((file) => ({
        name: file.name,
        type: file.type,
        size: file.size,
        content: file.content,
      })),
    };
    await AiChatAPI.stream(body, controller.signal, handleStreamMessage, () => {
      if (clearInput && generation === sendGeneration) chatInputRef.value?.clearDraft(message);
    });
    if (activeRequest?.id === requestId) failCurrentRequest(t("ai.chatPage.streamInterrupted"));
    chatMessagesRef.value?.scrollToBottom();
  } catch (cause) {
    if (generation === sendGeneration && activeRequest) {
      failCurrentRequest(cause instanceof Error ? cause.message : t("ai.chatPage.sendFailed"));
    }
  } finally {
    if (generation === sendGeneration) streamController = null;
  }
};

const isSuccessResponse = (responseData?: ApiResponse<unknown>) =>
  responseData?.success === true || responseData?.code === 0 || responseData?.code === 200;

// ============ 会话操作 ============
const handleSelectSession = async (
  session: Pick<ChatSession, "id" | "session_id" | "title">,
  restoring = false
) => {
  if (!isCurrentLogin()) return;
  const sessionId = session.id || session.session_id;
  if (!sessionId) {
    ElMessage.error(t("ai.chatPage.missingSessionId"));
    return;
  }
  stopGeneration();
  const generation = ++selectionGeneration;
  pendingSelectionId = sessionId;
  switchingSession.value = true;
  if (restoring) restoreRequired.value = true;
  try {
    const response = await AiChatAPI.getSessionDetail(sessionId);
    if (generation !== selectionGeneration || !isCurrentLogin()) return;
    const responseData = response.data;
    if (!isSuccessResponse(responseData) || !responseData.data) {
      if (!restoring)
        ElMessage.error(
          isSuccessResponse(responseData)
            ? t("ai.chatPage.sessionNotFound")
            : responseData?.msg || t("ai.chatPage.fetchSessionDetailFailed")
        );
      return;
    }

    const sessionData = responseData.data;
    const runs = sessionData.runs || [];
    const feedback = await QualityAPI.feedbackList({ session_id: sessionId, page_size: 100 }).catch(
      () => null
    );
    if (generation !== selectionGeneration || !isCurrentLogin()) return;
    setCurrentSession(sessionId);
    restoreRequired.value = false;
    currentLogContextId.value = null;
    sessionHasPendingApproval.value = Boolean(sessionData.has_pending_approval);
    error.value = "";
    messages.value = [];
    const feedbackByRun = new Map(
      feedback?.data?.data?.items?.map((item) => [item.run_id, item]) ?? []
    );

    runs.forEach((run) => {
      const runMessages = run.messages ?? [];
      runMessages.forEach((msg) => {
        if ((msg.role === "user" || msg.role === "assistant") && typeof msg.content === "string") {
          addMessage(msg.role, msg.content);
          const restored = messages.value[messages.value.length - 1];
          if (restored) {
            restored.citations = toCitations(msg.citations);
            restored.sessionId = sessionId;
            if (run.run_id) {
              restored.runId = run.run_id;
              restored.feedbackRating = feedbackByRun.get(run.run_id)?.rating;
              restored.feedbackComment = feedbackByRun.get(run.run_id)?.comment;
            }
            if (msg.role === "assistant") {
              const agentRun = msg.agent_run ?? run.agent_run;
              if (agentRun) {
                hydrateMessageFromAgentRun(restored, agentRun);
              } else {
                if (typeof msg.agent_run_id === "string" && msg.agent_run_id) {
                  restored.agentRunId = msg.agent_run_id;
                } else if (typeof run.agent_run_id === "string" && run.agent_run_id) {
                  restored.agentRunId = run.agent_run_id;
                }
                if (msg.agent_status) restored.agentStatus = msg.agent_status;
                else if (run.agent_status) restored.agentStatus = run.agent_status;
                if (msg.agent_access_denied) {
                  restored.agentAccessDenied = true;
                  restored.agentAccessDeniedReason = msg.agent_access_denied_reason || undefined;
                }
              }
              evidenceMessageId.value = restored.id;
            }
          }
        }
      });
    });

    isMobileDrawerOpen.value = false;
    chatMessagesRef.value?.scrollToBottom();
    if (!restoring)
      ElMessage.success(
        t("ai.chatPage.switchedSession", {
          title: session.title || t("ai.chatPage.unnamedSession"),
        })
      );
  } catch {
    if (generation === selectionGeneration && isCurrentLogin()) {
      if (!restoring) ElMessage.error(t("ai.chatPage.fetchSessionDetailFailed"));
    }
  } finally {
    if (generation === selectionGeneration) {
      pendingSelectionId = null;
      switchingSession.value = false;
    }
  }
};

const restoreSession = () => {
  const login = savedSession.value?.login;
  const sessionId = savedSession.value?.sessionId;
  if (
    loginSession &&
    isCurrentLogin() &&
    login === loginSession &&
    typeof sessionId === "string" &&
    sessionId
  ) {
    void handleSelectSession({ id: sessionId, session_id: sessionId, title: null }, true);
  }
};

const handleNewSession = () => {
  stopGeneration();
  selectionGeneration += 1;
  pendingSelectionId = null;
  switchingSession.value = false;
  restoreRequired.value = false;
  isMobileDrawerOpen.value = false;
  error.value = "";
  selectedCitation.value = null;
  setCurrentSession(null);
  currentLogContextId.value = null;
  sessionHasPendingApproval.value = false;
  messages.value = [];
  isEvidenceDrawerOpen.value = false;
  ElMessage.success(t("ai.chatPage.newConversationStarted"));
};

const handleDeleteSession = (sessionId: string) => {
  if (
    currentSessionId.value !== sessionId &&
    pendingSelectionId !== sessionId &&
    !(restoreRequired.value && savedSession.value?.sessionId === sessionId)
  )
    return;

  handleNewSession();
};

const handleClearChat = async () => {
  try {
    await ElMessageBox.confirm(
      t("ai.chatPage.clearConfirmMessage"),
      t("ai.chatPage.clearConfirmTitle"),
      {
        confirmButtonText: t("ai.common.confirm"),
        cancelButtonText: t("ai.common.cancel"),
        type: "warning",
      }
    );
    stopGeneration();
    selectionGeneration += 1;
    pendingSelectionId = null;
    switchingSession.value = false;
    messages.value = [];
    currentLogContextId.value = null;
    sessionHasPendingApproval.value = false;
    ElMessage.success(t("ai.chatPage.chatCleared"));
  } catch {
    ElMessage.info(t("ai.chatPage.clearCancelled"));
  }
};

const toggleSidebar = () => {
  if (isMobileViewport.value) {
    isMobileDrawerOpen.value = true;
    return;
  }

  isSidebarCollapsed.value = !isSidebarCollapsed.value;
  sidebarPanelSize.value = isSidebarCollapsed.value ? 64 : 220;
};

// ============ 生命周期 ============
const loadKnowledgeBases = async () => {
  try {
    const res = await KnowledgeAPI.optionselect();
    knowledgeBases.value = (res.data?.data || []).filter((item) => item.id != null);
  } catch {
    knowledgeBases.value = [];
  }
};

const loadRuntimeLogStatus = async () => {
  const requestId = ++runtimeLogStatusRequest;
  try {
    const response = await AiChatAPI.getRuntimeLogStatus();
    if (requestId !== runtimeLogStatusRequest) return;
    const status = response.data.data;
    logAvailability.value = status?.can_query ? "enabled" : "hidden";
  } catch {
    if (requestId !== runtimeLogStatusRequest) return;
    logAvailability.value = "error";
  }
};

onMounted(() => {
  loadKnowledgeBases();
  loadRuntimeLogStatus();
  restoreSession();
});
onUnmounted(() => {
  selectionGeneration += 1;
  pendingSelectionId = null;
  switchingSession.value = false;
  stopGeneration();
});
// 返回缓存视图时，重新加载离开前尚未完成的会话恢复。
onActivated(() => {
  loadRuntimeLogStatus();
  if (!currentSessionId.value && !switchingSession.value) restoreSession();
});
onDeactivated(() => {
  selectionGeneration += 1;
  pendingSelectionId = null;
  switchingSession.value = false;
  currentLogContextId.value = null;
  stopGeneration();
});
</script>

<style lang="scss" scoped>
.chat-workspace {
  box-sizing: border-box;
  flex: 0 0 auto;
  width: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.citation-preview {
  max-height: 65vh;
  overflow-y: auto;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.evidence-empty {
  font-size: 12px;
  line-height: 1.7;
  color: var(--fa-color-text-muted);
  overflow-wrap: anywhere;
}

.evidence-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--fa-glass-border);

  strong {
    font-size: 14px;
    font-weight: 600;
    color: var(--el-text-color-primary);
    letter-spacing: -0.01em;
  }
}

.request-progress {
  box-sizing: border-box;
  width: 100%;
  max-width: 900px;
  padding: 10px 20px 0;
  margin: 0 auto;
}

.builtin-tool-notice {
  display: flex;
  gap: 8px;
  align-items: center;
  max-width: fit-content;
  padding: 6px 12px;
  margin: 10px 20px 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--fa-color-text-secondary, #606266);
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  border-radius: 10px;
  -webkit-backdrop-filter: var(--fa-glass-blur);
  backdrop-filter: var(--fa-glass-blur);

  span {
    flex: 1;
    min-width: 0;
  }

  :deep(.el-button) {
    flex-shrink: 0;
    padding: 0 4px;
    font-size: 12px;
    font-weight: 500;
  }
}

.main-chat {
  height: 100%;
  overflow: hidden;
  background: var(--fa-glass-bg);
  border: 1px solid var(--fa-glass-border);
  border-radius: var(--fa-radius-bento);
  box-shadow: var(--fa-shadow-bento);
  -webkit-backdrop-filter: var(--fa-glass-blur);
  backdrop-filter: var(--fa-glass-blur);

  :deep(.chat-split-panel) {
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    background: transparent;
  }

  :deep(.sidebar-panel) {
    transition: flex-basis 0.25s ease;

    .sidebar {
      min-width: 0;
    }

    &.collapsed {
      .sidebar {
        overflow: hidden;
      }
    }
  }

  :deep(.center-panel) {
    display: flex;
    flex-direction: column;
    min-width: 0;
    background: transparent;
  }

  .chat-container {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;
    height: 100%;
    min-height: 0;
    overflow: hidden;
  }

  .chat-header {
    flex-shrink: 0;
    height: auto;
    padding: 0;
    background: transparent;
    border-bottom: 0;
  }

  .chat-main {
    flex: 1;
    min-height: 0;
    padding: 0;
    overflow: hidden;
  }

  .chat-footer {
    flex-shrink: 0;
    height: auto;
    min-height: 80px;
    padding: 0;
    background: transparent;
    border-top: 1px solid var(--fa-glass-border);

    .builtin-tool-notice {
      max-width: min(860px, calc(100% - 40px));
      margin: 10px auto 0;
    }
  }

  :deep(.evidence-panel) {
    padding: 14px;
    overflow-y: auto;
    background: var(--fa-glass-bg-inset);
    border-left: 1px solid var(--fa-glass-border);
  }

  :deep(.el-splitter-bar__dragger) {
    border-radius: 3px;
    transition: background-color 0.2s ease;
  }

  :deep(.el-splitter-bar__dragger:hover:not(.is-disabled)),
  :deep(.el-splitter-bar__dragger-active) {
    background: color-mix(in srgb, var(--theme-color) 12%, transparent);
  }

  @media (prefers-reduced-motion: reduce) {
    :deep(.sidebar-panel),
    :deep(.el-splitter-bar__dragger) {
      transition: none;
    }
  }
}
</style>
