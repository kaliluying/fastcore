import type { ComputedRef, Ref } from "vue";
import { ElMessage } from "element-plus";
import AiChatAPI from "@/api/module_ai/chat";
import { t } from "@/locales";
import type { ChatMessage, ChatProcessStage, UploadedFile } from "../types";
import { applyAgentSseEvent, isRecord } from "../components/chatAgentState";
import type { ChatTurn, ChatTurnState } from "../components/chatTurnState";

export interface UseChatStreamOptions {
  messages: Ref<ChatMessage[]>;
  turnState: ChatTurnState;
  error: Ref<string>;
  currentSessionId: Ref<string | null>;
  setCurrentSession: (sessionId: string | null) => void;
  sessionHasPendingApproval: Ref<boolean>;
  hasPendingApproval: ComputedRef<boolean>;
  switchingSession: Ref<boolean>;
  restoreRequired: Ref<boolean>;
  selectedKnowledgeBaseIds: Ref<number[]>;
  allowWriteTools?: Ref<boolean>;
  evidenceMessageId: Ref<string | null>;
  isCurrentLogin: () => boolean;
  generateId: () => string;
  addMessage: (type: "user" | "assistant", content: string, files?: UploadedFile[]) => void;
  refreshSidebars: () => void;
  scrollToBottom: () => void;
  clearDraft: (sentMessage: string) => void;
}

const VALID_STAGES = new Set([
  "routing",
  "querying_logs",
  "analyzing",
  "retrieving",
  "reranking",
  "generating",
]);

export function useChatStream(options: UseChatStreamOptions) {
  const {
    messages,
    turnState,
    error,
    currentSessionId,
    setCurrentSession,
    sessionHasPendingApproval,
    hasPendingApproval,
    switchingSession,
    restoreRequired,
    selectedKnowledgeBaseIds,
    allowWriteTools,
    evidenceMessageId,
    isCurrentLogin,
    generateId,
    addMessage,
    refreshSidebars,
    scrollToBottom,
    clearDraft,
  } = options;

  const { sending, processStage } = turnState;

  const failCurrentRequest = (turn: ChatTurn, reason: string) => {
    if (!turnState.finishTurn(turn, "error")) return;
    const message = messages.value.find((item) => item.id === turn.messageId);
    if (message) {
      message.loading = false;
      message.error = reason;
    }
    error.value = reason;
  };

  const applyStreamPayload = (
    message: ChatMessage,
    event: Record<string, unknown>,
    turn: ChatTurn
  ) => {
    const type = typeof event.type === "string" ? event.type : "";
    if (type === "stage" && typeof event.stage === "string" && VALID_STAGES.has(event.stage)) {
      processStage.value = event.stage as ChatProcessStage;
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
      if (event.error_code === "pending_approval_required") {
        sessionHasPendingApproval.value = true;
      }
      failCurrentRequest(
        turn,
        typeof event.message === "string" && event.message
          ? event.message
          : t("ai.chatPage.generateFailed")
      );
    }
    if (type === "done" || type === "cancelled") {
      const doneStatus = typeof event.status === "string" ? event.status : "succeeded";
      if (type === "done") {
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
      turnState.finishTurn(
        turn,
        type === "done" && doneStatus !== "awaiting_approval" ? "complete" : "idle"
      );
      if (type === "done") {
        refreshSidebars();
      }
    }
    scrollToBottom();
  };

  const handleStreamMessage = (turn: ChatTurn, data: string) => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(data);
    } catch {
      return;
    }
    if (!isRecord(parsed) || !isCurrentLogin()) return;
    if (!turnState.acceptsFrame(turn, parsed)) return;
    const message = messages.value.find((item) => item.id === turn.messageId);
    if (!message) return;
    applyStreamPayload(message, parsed, turn);
  };

  const haltActiveTurn = (turn: ChatTurn | null) => {
    if (!turn) return;
    const message = messages.value.find((item) => item.id === turn.messageId);
    if (!message) return;
    message.loading = false;
    message.stopped = true;
    if (
      message.agentRunId &&
      message.agentStatus &&
      ["pending", "running"].includes(message.agentStatus) &&
      typeof AiChatAPI.cancelAgentRun === "function"
    ) {
      const runId = message.agentRunId;
      const sessionEpoch = turnState.getSessionEpoch();
      void AiChatAPI.cancelAgentRun(runId)
        .then(() => {
          if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
          if (!messages.value.includes(message)) return;
          applyAgentSseEvent(message, {
            type: "cancelled",
            agent_run_id: runId,
            message: t("ai.chatPage.agentCancelledNote"),
          });
        })
        .catch(() => {
          if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
          if (!messages.value.includes(message)) return;
          ElMessage.error(t("ai.diagnosticAgent.cancelUnconfirmed"));
        });
    }
  };

  const stopGeneration = () => {
    haltActiveTurn(turnState.stop());
  };

  const resumeAgentRunStream = async (message: ChatMessage, afterSeq: number) => {
    const runId = message.agentRunId;
    if (!runId || !isCurrentLogin() || typeof AiChatAPI.streamAgentRun !== "function") return;
    error.value = "";
    const resumeId = `resume-${runId}-${generateId()}`;
    const turn = turnState.startTurn({
      id: resumeId,
      messageId: message.id,
      runId,
      isResume: true,
      stage: "analyzing",
    });
    message.loading = true;
    message.stopped = false;
    message.error = undefined;
    try {
      await AiChatAPI.streamAgentRun(runId, afterSeq, turn.controller.signal, (data) =>
        handleStreamMessage(turn, data)
      );
      if (turnState.isCurrentTurn(turn)) {
        failCurrentRequest(turn, t("ai.chatPage.streamInterrupted"));
      }
    } catch (cause) {
      if (turnState.isCurrentTurn(turn)) {
        failCurrentRequest(
          turn,
          cause instanceof Error ? cause.message : t("ai.chatPage.sendFailed")
        );
      }
    }
  };

  const handleSendMessage = async (
    message: string,
    files?: UploadedFile[],
    baseIds = selectedKnowledgeBaseIds.value,
    clearInput = true,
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
    error.value = "";
    const knowledgeBaseIds = [...baseIds];
    const question = message.trim() || t("ai.chatPage.attachmentQuestionFallback");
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
      request: { message: question, files, knowledgeBaseIds },
      retryOf,
    });
    evidenceMessageId.value = assistantId;
    const turn = turnState.startTurn({
      id: requestId,
      messageId: assistantId,
      stage: "preparing",
    });
    const body = {
      request_id: requestId,
      message: question,
      session_id: currentSessionId.value,
      knowledge_base_ids: knowledgeBaseIds,
      allow_write_tools: Boolean(allowWriteTools?.value),
      files: files?.map((file) => ({
        name: file.name,
        type: file.type,
        size: file.size,
        content: file.content,
      })),
    };
    try {
      await AiChatAPI.stream(
        body,
        turn.controller.signal,
        (data) => handleStreamMessage(turn, data),
        () => {
          if (clearInput && turnState.isCurrentTurn(turn)) clearDraft(message);
        }
      );
      if (turnState.isCurrentTurn(turn)) {
        failCurrentRequest(turn, t("ai.chatPage.streamInterrupted"));
      }
      scrollToBottom();
    } catch (cause) {
      if (turnState.isCurrentTurn(turn)) {
        failCurrentRequest(
          turn,
          cause instanceof Error ? cause.message : t("ai.chatPage.sendFailed")
        );
      }
    }
  };

  const retryMessage = (messageId: string) => {
    const message = messages.value.find((item) => item.id === messageId);
    if (message?.retriedMessageId || (message?.retryUntil || 0) > Date.now()) return;
    const request = message?.request;
    if (request) {
      void handleSendMessage(
        request.message,
        request.files,
        request.knowledgeBaseIds,
        false,
        messageId
      );
    }
  };

  return {
    haltActiveTurn,
    stopGeneration,
    resumeAgentRunStream,
    handleSendMessage,
    retryMessage,
  };
}
