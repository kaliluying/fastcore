<template>
  <div :class="['message-group', message.type]" :data-message-id="message.id" tabindex="-1">
    <div class="message-avatar">
      <div v-if="message.type === 'user'" class="user-avatar">
        <ElIcon><User /></ElIcon>
      </div>
      <div v-else class="ai-avatar">
        <ElIcon><ChatDotRound /></ElIcon>
      </div>
    </div>
    <div class="message-content">
      <div class="message-header">
        <strong class="sender-name">
          {{ message.type === "user" ? userName : t("ai.messageItem.assistantName") }}
        </strong>
        <FaCopyButton
          v-if="parsedContent.answer.trim()"
          :text="parsedContent.answer"
          class="copy-button"
          :aria-label="
            message.type === 'assistant'
              ? t('ai.messageItem.copyAnswer')
              : t('ai.messageItem.copyMessage')
          "
        >
          <ElIcon><CopyDocument /></ElIcon>
          <span>{{
            message.type === "assistant"
              ? t("ai.messageItem.copyAnswer")
              : t("ai.messageItem.copyMessage")
          }}</span>
        </FaCopyButton>
      </div>
      <div class="message-body">
        <div v-if="message.files && message.files.length > 0" class="message-files">
          <div v-for="file in message.files" :key="file.id" class="attached-file">
            <ElIcon class="file-icon"><Document /></ElIcon>
            <span class="file-name">{{ file.name }}</span>
            <span class="file-size">{{ formatFileSize(file.size) }}</span>
          </div>
        </div>
        <div v-if="parsedContent.thinking" class="thinking-panel">
          <ElButton
            text
            size="small"
            :icon="message.thinkingCollapsed ? ArrowDown : ArrowUp"
            class="thinking-toggle"
            @click="handleToggleThinking"
          >
            {{
              message.thinkingCollapsed
                ? t("ai.messageItem.expandThinking")
                : t("ai.messageItem.collapseThinking")
            }}
          </ElButton>
          <div v-show="!message.thinkingCollapsed" class="thinking-content">
            <FaMarkdownRenderer :content="parsedContent.thinking" />
          </div>
        </div>
        <p
          v-if="message.type === 'assistant' && message.agentAccessDenied"
          class="message-note message-note--warning agent-access-note"
          role="status"
        >
          <ElIcon class="note-icon"><Warning /></ElIcon>
          <span>{{
            message.agentAccessDeniedReason || t("ai.chatPage.agentAccessDeniedFallback")
          }}</span>
        </p>
        <div v-if="message.type === 'assistant' && hasInlineAgentCards" class="agent-inline-stack">
          <FaAgentToolCard
            v-for="card in message.toolCards || []"
            :key="card.key"
            :card="card"
            :run-id="message.agentRunId"
            @select-citation="emit('select-citation', $event)"
          />
          <article
            v-for="card in visibleAnalysisCards"
            :key="card.key"
            class="agent-inline-analysis"
            :aria-label="t('ai.diagnosticAgent.analysisAria')"
          >
            <div class="analysis-heading">
              <strong>{{
                t("ai.diagnosticAgent.analysisHeading", { round: card.modelCall })
              }}</strong>
              <span class="analysis-state">{{
                card.state === "streaming"
                  ? t("ai.diagnosticAgent.analysisStreaming")
                  : card.state === "interrupted"
                    ? t("ai.diagnosticAgent.analysisInterrupted")
                    : t("ai.diagnosticAgent.analysisComplete")
              }}</span>
            </div>
            <p class="analysis-text">
              {{ card.text || t("ai.diagnosticAgent.analysisWaiting") }}
            </p>
          </article>
          <FaAgentApprovalCard
            v-for="card in message.approvals || []"
            :key="card.key"
            :card="card"
            :run-status="message.agentStatus"
            :deciding="message.decidingApprovalId === card.approvalId"
            :approval-error="message.approvalError"
            :approval-conflict="Boolean(message.approvalConflict)"
            @decide="emit('decide-approval', card.approvalId, $event)"
          />
        </div>
        <div v-if="displayedAnswer" class="message-text">
          <FaMarkdownRenderer :content="displayedAnswer" />
          <span
            v-if="message.type === 'assistant' && message.loading"
            class="streaming-cursor"
            aria-hidden="true"
          />
        </div>
        <div
          v-if="
            message.type === 'assistant' &&
            message.loading &&
            !message.content &&
            !hasInlineAgentCards
          "
          class="typing-indicator"
        >
          <div class="typing-dots">
            <span></span>
            <span></span>
            <span></span>
          </div>
        </div>
      </div>
      <p v-if="message.warning" class="message-note message-note--warning" role="status">
        <ElIcon class="note-icon"><Warning /></ElIcon>
        <span>{{ message.warning }}</span>
      </p>
      <p v-if="message.retriedMessageId" class="message-note message-note--success" role="status">
        <ElIcon class="note-icon"><CircleCheck /></ElIcon>
        <span>{{ t("ai.messageItem.retriedSuccess", { error: message.error || "" }) }}</span>
      </p>
      <p v-else-if="message.error" class="message-note message-note--error" role="alert">
        <ElIcon class="note-icon"><CircleClose /></ElIcon>
        <span>{{ message.error }}</span>
      </p>
      <p v-if="message.stopped" class="message-note message-note--info">
        <ElIcon class="note-icon"><InfoFilled /></ElIcon>
        <span>{{ t("ai.messageItem.stoppedNote") }}</span>
      </p>
      <div v-if="message.type === 'assistant'" class="message-actions">
        <FaAnswerFeedback
          v-if="
            message.sessionId &&
            message.runId &&
            !message.loading &&
            !message.error &&
            !message.stopped &&
            !message.agentAccessDenied &&
            message.agentStatus !== 'awaiting_approval'
          "
          :session-id="message.sessionId"
          :run-id="message.runId"
          :initial-rating="message.feedbackRating"
          :initial-comment="message.feedbackComment"
        />
        <ElButton v-if="isAgentActive" link type="danger" @click="emit('cancel-agent-run')">{{
          t("ai.chatPage.cancelAgentRun")
        }}</ElButton>
        <ElButton
          v-if="message.retriedMessageId"
          link
          type="primary"
          @click="emit('show-retry', message.retriedMessageId)"
          >{{ t("ai.messageItem.viewRetriedAnswer") }}</ElButton
        >
        <ElButton
          v-else-if="
            message.error && message.request && message.errorCode !== 'log_context_expired'
          "
          link
          type="primary"
          :disabled="retrySeconds > 0"
          @click="emit('retry')"
          >{{
            retrySeconds > 0
              ? t("ai.messageItem.retryAfterSeconds", { seconds: retrySeconds })
              : t("ai.messageItem.retryQuestion")
          }}</ElButton
        >
        <ElButton
          v-if="message.citations?.length"
          class="action-btn--citations"
          @click="emit('show-citations')"
        >
          <ElIcon class="citations-icon"><Document /></ElIcon>
          <span>{{ t("ai.messageItem.viewCitations", { count: message.citations.length }) }}</span>
        </ElButton>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, watch } from "vue";
import { useIntervalFn, useNow } from "@vueuse/core";
import {
  User,
  ChatDotRound,
  CopyDocument,
  ArrowDown,
  ArrowUp,
  Document,
  Warning,
  CircleCheck,
  CircleClose,
  InfoFilled,
} from "@element-plus/icons-vue";
import { useUserStoreHook } from "@stores";
import type { ChatAgentApprovalDecision } from "@/api/module_ai/chat";
import type { ChatCitation, ChatMessage } from "../types";
import { useSmoothStream } from "../composables/useSmoothStream";
import FaAnswerFeedback from "./FaAnswerFeedback.vue";
import FaAgentToolCard from "./FaAgentToolCard.vue";
import FaAgentApprovalCard from "./FaAgentApprovalCard.vue";
import FaCopyButton from "@/components/others/fa-copy-button/index.vue";
import { t } from "@/locales";

interface Props {
  message: ChatMessage;
}

interface Emits {
  (e: "toggle-thinking"): void;
  (e: "retry"): void;
  (e: "show-retry", messageId: string): void;
  (e: "show-citations"): void;
  (e: "select-citation", citation: ChatCitation): void;
  (e: "decide-approval", approvalId: string, decision: ChatAgentApprovalDecision): void;
  (e: "cancel-agent-run"): void;
}

const props = defineProps<Props>();
const emit = defineEmits<Emits>();
const { now, pause, resume } = useNow({
  controls: true,
  scheduler: (callback) => useIntervalFn(callback, 1000, { immediate: false }),
});
const retrySeconds = computed(() =>
  Math.max(0, Math.ceil(((props.message.retryUntil || 0) - now.value.getTime()) / 1000))
);
watch(
  () => props.message.retryUntil,
  (until) => {
    now.value = new Date();
    if (until && until > Date.now()) resume();
    else pause();
  },
  { immediate: true }
);
watch(retrySeconds, (seconds) => {
  if (!seconds) pause();
});

const userStore = useUserStoreHook();

const userName = computed(() => userStore.basicInfo.name || t("ai.messageItem.defaultUser"));

function parseThinkingContent(content: string) {
  const thinkingParts: string[] = [];
  let answer = content;
  // Only leading thought sections are metadata; tags in the answer remain literal Markdown.
  while (answer) {
    const match = answer.match(
      /^(?:[ \t]*\r?\n)* {0,3}<(think(?:ing)?)>([\s\S]*?)(?:<\/\1>|$)(?:\r?\n)*/i
    );
    if (!match) break;
    const thinking = match[2]?.trim();
    if (thinking) thinkingParts.push(thinking);
    answer = answer.slice(match[0].length);
  }

  return {
    thinking: thinkingParts.join("\n\n"),
    answer,
  };
}

const parsedContent = computed(() => {
  if (props.message.type !== "assistant") {
    return { thinking: "", answer: props.message.content };
  }
  return parseThinkingContent(props.message.content);
});

const answerSource = computed(() => parsedContent.value.answer);
const isStreaming = computed(
  () => props.message.type === "assistant" && Boolean(props.message.loading)
);

const { displayedText: displayedAnswer } = useSmoothStream(answerSource, isStreaming);

const visibleAnalysisCards = computed(() => {
  const analyses = props.message.analysisCards || [];
  if (!analyses.length) return [];
  const hasToolsOrApprovals = Boolean(
    props.message.toolCards?.length || props.message.approvals?.length
  );
  if (!hasToolsOrApprovals) return [];
  const finalAnswer = parsedContent.value.answer.trim();
  return analyses.filter((card) => {
    const text = card.text.trim();
    return Boolean(text) && text !== finalAnswer;
  });
});

const hasInlineAgentCards = computed(() =>
  Boolean(
    props.message.toolCards?.length ||
    visibleAnalysisCards.value.length ||
    props.message.approvals?.length
  )
);

const isAgentActive = computed(
  () =>
    Boolean(props.message.agentRunId) &&
    Boolean(
      props.message.agentStatus &&
      ["pending", "running", "awaiting_approval"].includes(props.message.agentStatus)
    )
);

const handleToggleThinking = () => {
  emit("toggle-thinking");
};

const formatFileSize = (bytes: number): string => {
  if (bytes === 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + " " + sizes[i];
};
</script>

<style lang="scss" scoped>
.message-group {
  display: flex;
  gap: 14px;
  margin-bottom: 24px;
  outline: none;

  .message-avatar {
    flex-shrink: 0;

    .user-avatar {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 34px;
      height: 34px;
      font-size: 15px;
      color: #fff;
      background: var(--theme-color);
      border-radius: 10px;
      box-shadow: 0 4px 12px -2px color-mix(in srgb, var(--theme-color) 35%, transparent);
    }

    .ai-avatar {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 34px;
      height: 34px;
      font-size: 16px;
      color: #fff;
      background: linear-gradient(
        135deg,
        var(--el-color-success),
        color-mix(in srgb, var(--el-color-success) 70%, #06b6d4)
      );
      border-radius: 10px;
      box-shadow: 0 4px 12px -2px color-mix(in srgb, var(--el-color-success) 35%, transparent);
    }
  }

  .message-content {
    flex: 1;
    min-width: 0;

    .message-header {
      display: flex;
      gap: 8px;
      align-items: center;
      justify-content: flex-start;
      margin-bottom: 6px;

      .sender-name {
        font-size: 13px;
        font-weight: 600;
        color: var(--fa-color-text-muted);
      }

      .copy-button {
        display: inline-flex;
        gap: 5px;
        align-items: center;
        height: 26px !important;
        padding: 0 9px;
        font-size: 11.5px;
        color: var(--fa-color-text-muted);
        background: var(--fa-glass-bg-inset);
        border: 1px solid var(--fa-glass-border);
        border-radius: var(--fa-radius-control);
        box-shadow: var(--fa-shadow-bento);
        opacity: 1;
        transition:
          color var(--fa-motion-control),
          background-color var(--fa-motion-control),
          border-color var(--fa-motion-control),
          box-shadow var(--fa-motion-control);

        :deep(> span) {
          display: inline-flex;
          gap: 5px;
          align-items: center;
        }

        &:hover {
          color: var(--theme-color);
          background: var(--fa-glass-bg-elevated);
          border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
          box-shadow: var(--fa-shadow-bento-hover);
        }
      }
    }

    .message-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin-top: 12px;

      :deep(.action-btn--citations) {
        display: inline-flex;
        gap: 5px;
        align-items: center;
        height: 28px;
        padding: 0 12px;
        font-size: 12px;
        font-weight: 500;
        color: var(--theme-color);
        background: var(--fa-glass-bg-inset);
        border: 1px solid var(--fa-glass-border);
        border-radius: 14px;
        box-shadow: var(--fa-shadow-bento);
        -webkit-backdrop-filter: var(--fa-glass-blur);
        backdrop-filter: var(--fa-glass-blur);
        transition: all var(--fa-motion-control);

        .citations-icon {
          font-size: 13px;
        }

        &:hover {
          color: var(--theme-color);
          background: color-mix(in srgb, var(--theme-color) 18%, var(--fa-glass-bg-inset));
          border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
          box-shadow: var(--fa-shadow-bento-hover);
          transform: translateY(-1px);
        }

        &:active {
          transform: translateY(0);
        }
      }
    }

    .message-body {
      width: 100%;
      min-width: 0;

      .message-files {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin-bottom: 10px;

        .attached-file {
          display: flex;
          gap: 6px;
          align-items: center;
          padding: 6px 12px;
          font-size: 12px;
          background: var(--fa-glass-bg-inset);
          border: 1px solid var(--fa-glass-border);
          border-radius: 8px;
          box-shadow: var(--fa-shadow-bento);

          .file-icon {
            font-size: 15px;
            color: var(--theme-color);
          }

          .file-name {
            max-width: 140px;
            overflow: hidden;
            text-overflow: ellipsis;
            font-weight: 500;
            white-space: nowrap;
          }

          .file-size {
            color: var(--fa-color-text-muted);
          }
        }
      }

      .thinking-panel {
        width: 100%;
        max-width: 760px;
        margin-bottom: 12px;
        overflow: hidden;
        background: var(--fa-glass-bg-inset);
        border: 1px solid var(--fa-glass-border);
        border-left: 3px solid var(--theme-color);
        border-radius: var(--fa-radius-bento);
        -webkit-backdrop-filter: var(--fa-glass-blur);
        backdrop-filter: var(--fa-glass-blur);
      }

      .thinking-toggle {
        padding: 0;
        margin: 8px 12px;
        font-size: 12px;
        font-weight: 500;
        color: var(--fa-color-text-muted);

        &:hover {
          color: var(--theme-color);
        }
      }

      .thinking-content {
        padding: 4px 14px 12px;
        font-size: 13px;
        line-height: 1.6;
        color: var(--fa-color-text-muted);
        border-top: 1px dashed var(--fa-glass-border);
      }

      .agent-access-note {
        margin: 0 0 10px;
      }

      .agent-inline-stack {
        display: grid;
        gap: 10px;
        width: 100%;
        min-width: 0;
        margin-bottom: 12px;
      }

      .agent-inline-analysis {
        display: grid;
        gap: 6px;
        padding: 10px 12px;
        font-size: 13px;
        background: var(--fa-glass-bg-inset);
        border: 1px solid var(--fa-glass-border);
        border-left: 3px solid var(--theme-color);
        border-radius: var(--fa-radius-control);

        .analysis-heading {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          align-items: center;
          justify-content: space-between;
          font-size: 12.5px;
          color: var(--fa-color-text);
        }

        .analysis-state {
          font-size: 11.5px;
          color: var(--fa-color-text-muted);
        }

        .analysis-text {
          margin: 0;
          line-height: 1.6;
          color: var(--fa-color-text-muted);
          overflow-wrap: anywhere;
          white-space: pre-wrap;
        }
      }

      .message-text {
        min-width: 0;
        max-width: 100%;
        font-size: 15px;
        line-height: 1.72;
        color: var(--fa-color-text);
        overflow-wrap: anywhere;
      }

      .streaming-cursor {
        display: inline-block;
        width: 6px;
        height: 15px;
        margin-left: 4px;
        vertical-align: -1px;
        background-color: var(--theme-color);
        border-radius: 2px;
        animation: cursor-blink 0.9s infinite ease-in-out;
      }

      .typing-indicator {
        display: flex;
        align-items: center;
        padding: 8px 0;

        .typing-dots {
          display: flex;
          gap: 5px;

          span {
            width: 7px;
            height: 7px;
            background: var(--theme-color);
            border-radius: 50%;
            opacity: 0.7;
            animation: typing 1.4s infinite ease-in-out;

            &:nth-child(1) {
              animation-delay: 0s;
            }

            &:nth-child(2) {
              animation-delay: 0.2s;
            }

            &:nth-child(3) {
              animation-delay: 0.4s;
            }
          }
        }
      }
    }

    .message-note {
      display: inline-flex;
      gap: 6px;
      align-items: center;
      max-width: 100%;
      padding: 6px 12px;
      margin: 10px 0 0;
      font-size: 12px;
      line-height: 1.5;
      border-radius: var(--fa-radius-control);

      .note-icon {
        flex-shrink: 0;
        font-size: 14px;
      }

      &--warning {
        color: var(--el-color-warning-dark-2);
        background: color-mix(in srgb, var(--el-color-warning) 10%, var(--fa-color-surface));
        border: 1px solid color-mix(in srgb, var(--el-color-warning) 25%, transparent);
      }

      &--success {
        color: var(--el-color-success-dark-2);
        background: color-mix(in srgb, var(--el-color-success) 10%, var(--fa-color-surface));
        border: 1px solid color-mix(in srgb, var(--el-color-success) 25%, transparent);
      }

      &--error {
        color: var(--el-color-danger-dark-2);
        background: color-mix(in srgb, var(--el-color-danger) 10%, var(--fa-color-surface));
        border: 1px solid color-mix(in srgb, var(--el-color-danger) 25%, transparent);
      }

      &--info {
        color: var(--fa-color-text-muted);
        background: var(--fa-color-surface-raised);
        border: 1px solid var(--fa-color-border);
      }
    }
  }

  &.user {
    flex-direction: row-reverse;

    .message-content {
      display: flex;
      flex-direction: column;
      align-items: flex-end;

      .message-header {
        flex-direction: row-reverse;

        .sender-name {
          text-align: right;
        }
      }

      .message-actions {
        justify-content: flex-end;
      }

      .message-body {
        display: flex;
        flex-direction: column;
        align-items: flex-end;
        width: 100%;

        .message-files {
          justify-content: flex-end;
        }

        .message-text {
          width: fit-content;
          max-width: 82%;
          padding: 10px 16px;
          color: var(--fa-color-text);
          letter-spacing: -0.01em;
          background: color-mix(in srgb, var(--theme-color) 12%, var(--fa-glass-bg-elevated));
          border: 1px solid color-mix(in srgb, var(--theme-color) 26%, var(--fa-glass-border));
          border-radius: 18px 6px 18px 18px;
          box-shadow: 0 4px 16px -2px color-mix(in srgb, var(--theme-color) 16%, transparent);
          -webkit-backdrop-filter: var(--fa-glass-blur);
          backdrop-filter: var(--fa-glass-blur);
        }
      }
    }
  }

  &.assistant {
    .message-content {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .typing-dots span,
    .streaming-cursor {
      animation: none !important;
    }

    .copy-button,
    :deep(.action-btn--citations) {
      transition: none;
    }
  }
}

@keyframes typing {
  0%,
  60%,
  100% {
    transform: translateY(0);
  }

  30% {
    transform: translateY(-4px);
  }
}

@keyframes cursor-blink {
  0%,
  100% {
    opacity: 1;
    transform: scaleY(1);
  }

  50% {
    opacity: 0.15;
    transform: scaleY(0.7);
  }
}

@media (width <= 640px) {
  .message-group {
    gap: 10px;
    margin-bottom: 18px;

    .message-content .message-header .copy-button {
      height: 30px !important;
    }

    &.user .message-content .message-body .message-text {
      max-width: 92%;
      padding: 10px 14px;
      border-radius: 16px 4px 16px 16px;
    }
  }
}
</style>

<!-- 暗色下覆盖 highlight.js 亮色主题，避免代码块发白底 -->
<style lang="scss">
html.dark .chat-messages .message-text .markdown-content {
  pre.hljs,
  code.hljs {
    color: var(--el-text-color-regular) !important;
    background: var(--el-fill-color) !important;
  }

  .hljs-comment,
  .hljs-quote {
    color: var(--el-text-color-secondary) !important;
  }

  .hljs-keyword,
  .hljs-selector-tag,
  .hljs-built_in {
    color: var(--el-color-primary) !important;
  }

  .hljs-string,
  .hljs-title,
  .hljs-attr {
    color: var(--el-color-success) !important;
  }

  .hljs-number,
  .hljs-literal {
    color: var(--el-color-warning) !important;
  }
}
</style>
