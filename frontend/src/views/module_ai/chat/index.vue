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
            />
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
            <p v-if="logAvailability === 'error'" class="builtin-tool-notice">
              {{ t("ai.chatPage.logServiceError") }}
              <ElButton link @click="loadRuntimeLogStatus">{{ t("ai.common.retry") }}</ElButton>
            </p>
            <FaChatInput
              ref="chatInputRef"
              v-model:allow-write-tools="allowWriteTools"
              :can-write-tools="canWriteTools"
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
import { Auth } from "@/utils/auth";
import AiChatAPI from "@/api/module_ai/chat";
import KnowledgeAPI, { type KnowledgeBase } from "@/api/module_ai/knowledge";
import UsagePanel from "@/views/module_ai/model-config/UsagePanel.vue";
import type { ChatMessage, ChatCitation, UploadedFile } from "./types";
import { hasMessagePendingApproval } from "./components/chatAgentState";
import { createChatTurnState } from "./components/chatTurnState";
import { useChatStream } from "./composables/useChatStream";
import { useChatAgentActions } from "./composables/useChatAgentActions";
import { useChatSessions } from "./composables/useChatSessions";
import FaRuntimeLogReport from "./components/FaRuntimeLogReport.vue";
import FaSidebar from "./components/FaSidebar.vue";
import FaChatNavbar from "./components/FaChatNavbar.vue";
import FaChatMessages from "./components/FaChatMessages.vue";
import FaChatInput from "./components/FaChatInput.vue";
import FaAiProcessStatus from "@/views/module_ai/components/FaAiProcessStatus.vue";
import FaCitationList from "@/views/module_ai/components/FaCitationList.vue";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { t } from "@/locales";

// 核心状态
const messages = ref<ChatMessage[]>([]);
const usageOpen = ref(false);
const turnState = createChatTurnState();
const { sending, processStage } = turnState;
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
const canWriteTools = ref(false);
const allowWriteTools = ref(false);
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
const activeLogResults = computed(() => {
  if (logAvailability.value !== "enabled") return [];
  const target = messages.value.find((message) => message.id === evidenceMessageId.value);
  if (!target || target.agentAccessDenied) return [];
  return target.logResults || [];
});
const selectedCitation = ref<ChatCitation | null>(null);
const isEvidenceDrawerOpen = ref(false);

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
const isMobileDrawerOpen = ref(false);
const isMobileViewport = useMediaQuery("(max-width: 768px)");
const chatWorkspaceRef = ref<HTMLElement>();
const { top: chatTop } = useElementBounding(chatWorkspaceRef);
const { height: viewportHeight } = useWindowSize();
const workspaceHeight = computed(
  () => `${Math.max(280, viewportHeight.value - Math.max(0, chatTop.value) - 12)}px`
);

const generateId = () => Date.now().toString(36) + Math.random().toString(36).slice(2);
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
const refreshSidebars = () => {
  sidebarRef.value?.loadSessions();
  mobileSidebarRef.value?.loadSessions();
};
const scrollToBottom = () => chatMessagesRef.value?.scrollToBottom();
const clearDraft = (sentMessage: string) => chatInputRef.value?.clearDraft(sentMessage);

// 组合流式对话、Agent 审批/取消、会话切换与恢复逻辑
const { haltActiveTurn, stopGeneration, resumeAgentRunStream, handleSendMessage, retryMessage } =
  useChatStream({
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
  });

const { handleDecideApproval, handleCancelAgentRun } = useChatAgentActions({
  messages,
  turnState,
  sessionHasPendingApproval,
  isCurrentLogin,
  resumeAgentRunStream,
});

const {
  invalidateSession,
  resetPendingSelection,
  handleSelectSession,
  restoreSession,
  handleNewSession,
  handleDeleteSession,
  handleClearChat,
} = useChatSessions({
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
});

const showCitations = (messageId: string) => {
  evidenceMessageId.value = messageId;
  isEvidenceDrawerOpen.value = true;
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
    canWriteTools.value = Boolean(status?.can_write_tools);
    if (!canWriteTools.value) allowWriteTools.value = false;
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
  invalidateSession();
  resetPendingSelection();
});
// 返回缓存视图时，重新加载离开前尚未完成的会话恢复。
onActivated(() => {
  loadRuntimeLogStatus();
  if (!currentSessionId.value && !switchingSession.value) restoreSession();
});
onDeactivated(() => {
  invalidateSession();
  resetPendingSelection();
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
