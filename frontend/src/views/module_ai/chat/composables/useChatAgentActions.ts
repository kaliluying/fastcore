import type { Ref } from "vue";
import { ElMessage } from "element-plus";
import type { ChatAgentApprovalDecision } from "@/api/module_ai/chat";
import AiChatAPI from "@/api/module_ai/chat";
import { isHttpError } from "@/utils/http";
import { t } from "@/locales";
import type { ChatMessage } from "../types";
import { applyAgentSseEvent } from "../components/chatAgentState";
import type { ChatTurnState } from "../components/chatTurnState";

export interface UseChatAgentActionsOptions {
  messages: Ref<ChatMessage[]>;
  turnState: ChatTurnState;
  sessionHasPendingApproval: Ref<boolean>;
  isCurrentLogin: () => boolean;
  resumeAgentRunStream: (message: ChatMessage, afterSeq: number) => Promise<void>;
}

export function useChatAgentActions(options: UseChatAgentActionsOptions) {
  const { messages, turnState, sessionHasPendingApproval, isCurrentLogin, resumeAgentRunStream } =
    options;

  const handleDecideApproval = async (
    messageId: string,
    approvalId: string,
    decision: ChatAgentApprovalDecision
  ) => {
    const message = messages.value.find((item) => item.id === messageId);
    if (!message?.agentRunId || !isCurrentLogin() || message.decidingApprovalId) return;
    if (decision === "approve" && message.approvalConflict) return;
    const runId = message.agentRunId;
    const sessionEpoch = turnState.getSessionEpoch();
    message.decidingApprovalId = approvalId;
    message.approvalError = undefined;
    message.approvalConflict = false;
    try {
      await AiChatAPI.decideAgentApproval(runId, approvalId, decision);
      if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
      if (!messages.value.includes(message)) return;
      sessionHasPendingApproval.value = false;
      message.agentStatus = "running";
      message.decidingApprovalId = undefined;
      await resumeAgentRunStream(message, message.agentLastSeq || 0);
    } catch (cause) {
      if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
      if (!messages.value.includes(message)) return;
      message.decidingApprovalId = undefined;
      message.approvalError =
        isHttpError(cause) && cause.message
          ? cause.message
          : t("ai.diagnosticAgent.approvalUnconfirmed");
      // 只有确定性的 4xx 业务拒绝才锁定批准，拒绝按钮保持可点击。
      const status = isHttpError(cause)
        ? ((cause.data as { status_code?: number } | undefined)?.status_code ?? cause.code)
        : undefined;
      message.approvalConflict = typeof status === "number" && status >= 400 && status < 500;
    }
  };

  const handleCancelAgentRun = async (messageId: string) => {
    const message = messages.value.find((item) => item.id === messageId);
    if (!message?.agentRunId || !isCurrentLogin()) return;
    const runId = message.agentRunId;
    const sessionEpoch = turnState.getSessionEpoch();
    if (turnState.activeTurnFor()?.messageId === messageId) {
      turnState.stop();
    }
    try {
      await AiChatAPI.cancelAgentRun(runId);
      if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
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
      if (!isCurrentLogin() || !turnState.isSessionCurrent(sessionEpoch)) return;
      ElMessage.error(t("ai.diagnosticAgent.cancelUnconfirmed"));
    }
  };

  return {
    handleDecideApproval,
    handleCancelAgentRun,
  };
}
