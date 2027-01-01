import type { Ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { ChatSession } from "@/api/module_ai/chat";
import AiChatAPI from "@/api/module_ai/chat";
import QualityAPI from "@/api/module_ai/quality";
import { t } from "@/locales";
import type { ChatCitation, ChatMessage } from "../types";
import { hydrateMessageFromAgentRun, toChatCitations } from "../components/chatAgentState";
import type { ChatTurn, ChatTurnState } from "../components/chatTurnState";

export interface SavedSessionState {
  login: string;
  sessionId: string;
}

export interface UseChatSessionsOptions {
  messages: Ref<ChatMessage[]>;
  turnState: ChatTurnState;
  error: Ref<string>;
  currentSessionId: Ref<string | null>;
  savedSession: Ref<SavedSessionState>;
  loginSession: string;
  isCurrentLogin: () => boolean;
  setCurrentSession: (sessionId: string | null) => void;
  restoreRequired: Ref<boolean>;
  switchingSession: Ref<boolean>;
  sessionHasPendingApproval: Ref<boolean>;
  evidenceMessageId: Ref<string | null>;
  selectedCitation: Ref<ChatCitation | null>;
  isEvidenceDrawerOpen: Ref<boolean>;
  isMobileDrawerOpen: Ref<boolean>;
  addMessage: (type: "user" | "assistant", content: string) => void;
  haltActiveTurn: (turn: ChatTurn | null) => void;
  resumeAgentRunStream: (message: ChatMessage, afterSeq: number) => Promise<void>;
  scrollToBottom: () => void;
}

const isSuccessResponse = (responseData?: ApiResponse<unknown>) =>
  responseData?.success === true || responseData?.code === 0 || responseData?.code === 200;

export function useChatSessions(options: UseChatSessionsOptions) {
  const {
    messages,
    turnState,
    error,
    currentSessionId,
    savedSession,
    loginSession,
    isCurrentLogin,
    setCurrentSession,
    restoreRequired,
    switchingSession,
    sessionHasPendingApproval,
    evidenceMessageId,
    selectedCitation,
    isEvidenceDrawerOpen,
    isMobileDrawerOpen,
    addMessage,
    haltActiveTurn,
    resumeAgentRunStream,
    scrollToBottom,
  } = options;

  let pendingSelectionId: string | null = null;
  let selectionGeneration = 0;

  const invalidateSession = () => {
    selectionGeneration += 1;
    haltActiveTurn(turnState.invalidateSession());
  };

  const resetPendingSelection = () => {
    pendingSelectionId = null;
    switchingSession.value = false;
  };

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
    const selection = ++selectionGeneration;
    if (!switchingSession.value) haltActiveTurn(turnState.stop());
    pendingSelectionId = sessionId;
    switchingSession.value = true;
    if (restoring) restoreRequired.value = true;
    try {
      const response = await AiChatAPI.getSessionDetail(sessionId);
      if (selection !== selectionGeneration || !isCurrentLogin()) return;
      const responseData = response.data;
      if (!isSuccessResponse(responseData) || !responseData.data) {
        if (!restoring) {
          ElMessage.error(
            isSuccessResponse(responseData)
              ? t("ai.chatPage.sessionNotFound")
              : responseData?.msg || t("ai.chatPage.fetchSessionDetailFailed")
          );
        }
        return;
      }

      const sessionData = responseData.data;
      const runs = sessionData.runs || [];
      const feedback = await QualityAPI.feedbackList({ session_id: sessionId, page_size: 100 }).catch(
        () => null
      );
      if (selection !== selectionGeneration || !isCurrentLogin()) return;
      turnState.invalidateSession();
      setCurrentSession(sessionId);
      restoreRequired.value = false;
      sessionHasPendingApproval.value = Boolean(sessionData.has_pending_approval);
      error.value = "";
      messages.value = [];
      let pendingResumeMessage: ChatMessage | null = null;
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
              restored.citations = toChatCitations(msg.citations);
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
                if (
                  restored.agentRunId &&
                  !restored.agentAccessDenied &&
                  restored.agentStatus &&
                  ["pending", "running"].includes(restored.agentStatus)
                ) {
                  pendingResumeMessage = restored;
                }
                evidenceMessageId.value = restored.id;
              }
            }
          }
        });
      });

      isMobileDrawerOpen.value = false;
      scrollToBottom();
      if (!restoring) {
        ElMessage.success(
          t("ai.chatPage.switchedSession", {
            title: session.title || t("ai.chatPage.unnamedSession"),
          })
        );
      }
      const activeResumeTarget = pendingResumeMessage as ChatMessage | null;
      if (
        activeResumeTarget?.agentRunId &&
        turnState.activeTurnFor()?.runId !== activeResumeTarget.agentRunId
      ) {
        void resumeAgentRunStream(activeResumeTarget, activeResumeTarget.agentLastSeq || 0);
      }
    } catch {
      if (selection === selectionGeneration && isCurrentLogin()) {
        if (!restoring) ElMessage.error(t("ai.chatPage.fetchSessionDetailFailed"));
      }
    } finally {
      if (selection === selectionGeneration) {
        resetPendingSelection();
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
    invalidateSession();
    resetPendingSelection();
    restoreRequired.value = false;
    isMobileDrawerOpen.value = false;
    error.value = "";
    selectedCitation.value = null;
    setCurrentSession(null);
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
      invalidateSession();
      resetPendingSelection();
      messages.value = [];
      sessionHasPendingApproval.value = false;
      ElMessage.success(t("ai.chatPage.chatCleared"));
    } catch {
      ElMessage.info(t("ai.chatPage.clearCancelled"));
    }
  };

  return {
    invalidateSession,
    resetPendingSelection,
    handleSelectSession,
    restoreSession,
    handleNewSession,
    handleDeleteSession,
    handleClearChat,
  };
}
