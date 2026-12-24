<template>
  <article
    class="agent-approval-card"
    :class="`agent-approval-card--${card.status}`"
    :aria-label="t('ai.diagnosticAgent.approvalAria')"
    :data-approval-id="card.approvalId"
  >
    <div class="approval-heading">
      <strong>{{
        t("ai.diagnosticAgent.approvalHeading", {
          name: card.preview.title || card.tool,
        })
      }}</strong>
      <ElTag :type="stateBadge.type" size="small">
        {{ stateBadge.text }}
      </ElTag>
    </div>

    <p class="approval-summary">
      {{ card.preview.summary || t("ai.diagnosticAgent.approvalNoSummary") }}
    </p>

    <ul v-if="card.preview.changes.length" class="approval-changes">
      <li v-for="(change, index) in card.preview.changes" :key="`${index}-${change.field}`">
        <strong class="change-field">{{ change.field }}</strong>
        <span class="change-diff">
          <code class="change-before">{{ change.before }}</code>
          <span class="change-arrow" aria-hidden="true">→</span>
          <code class="change-after">{{ change.after }}</code>
        </span>
      </li>
    </ul>

    <p v-if="card.preview.affected_ids.length" class="approval-meta">
      {{
        t("ai.diagnosticAgent.affectedIds", {
          ids: card.preview.affected_ids.join("、"),
        })
      }}
    </p>

    <ul v-if="card.preview.side_effects.length" class="approval-effects">
      <li v-for="effect in card.preview.side_effects" :key="effect">{{ effect }}</li>
    </ul>

    <p v-if="approvalError" role="alert" class="approval-error">
      {{ approvalError }}
    </p>

    <div v-if="canDecide" class="approval-actions">
      <ElButton
        type="primary"
        size="small"
        :disabled="!canApprove"
        :loading="deciding"
        @click="emit('decide', 'approve')"
      >
        {{ t("ai.diagnosticAgent.approveExecute") }}
      </ElButton>
      <ElButton size="small" :disabled="deciding" @click="emit('decide', 'reject')">
        {{ t("ai.diagnosticAgent.reject") }}
      </ElButton>
    </div>

    <p v-if="card.decidedAt" class="approval-meta">
      {{
        t("ai.diagnosticAgent.approvalTime", {
          time: formatTime(card.decidedAt),
        })
      }}
    </p>
  </article>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { ChatAgentApprovalDecision, ChatAgentRunStatus } from "@/api/module_ai/chat";
import { t } from "@/locales";
import type { AgentApprovalCard } from "./diagnosticAgentTimeline";

defineOptions({ name: "FaAgentApprovalCard" });

interface Props {
  card: AgentApprovalCard;
  runStatus?: ChatAgentRunStatus;
  deciding?: boolean;
  approvalError?: string;
  approvalConflict?: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  runStatus: "awaiting_approval",
  deciding: false,
  approvalError: "",
  approvalConflict: false,
});

const emit = defineEmits<{ decide: [decision: ChatAgentApprovalDecision] }>();

const stateBadge = computed(() => {
  if (props.card.status === "rejected") {
    return { text: t("ai.diagnosticAgent.approvalRejectedState"), type: "info" as const };
  }
  if (props.card.status === "executed") {
    return { text: t("ai.diagnosticAgent.approvalExecutedState"), type: "success" as const };
  }
  if (props.card.status === "approved") {
    return { text: t("ai.diagnosticAgent.approvalApprovedState"), type: "primary" as const };
  }
  if (props.runStatus === "cancelled") {
    return { text: t("ai.diagnosticAgent.approvalCancelledState"), type: "info" as const };
  }
  if (props.runStatus === "awaiting_approval") {
    return { text: t("ai.diagnosticAgent.approvalPendingState"), type: "warning" as const };
  }
  return { text: t("ai.diagnosticAgent.approvalIdleState"), type: "info" as const };
});

const canDecide = computed(
  () => props.runStatus === "awaiting_approval" && props.card.status === "pending"
);

// 4xx 冲突（如数据已变化/撤权）只锁批准，不锁拒绝，保证用户能跳出失效预览。
const canApprove = computed(() => canDecide.value && !props.deciding && !props.approvalConflict);

const formatTime = (value: string) => value.replace("T", " ").split(".")[0] || value;
</script>

<style scoped lang="scss">
.agent-approval-card {
  display: grid;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 12px 14px;
  font-size: 13px;
  color: var(--fa-color-text);
  background: var(--fa-color-surface);
  border: 1px solid color-mix(in srgb, var(--el-color-warning) 42%, var(--fa-glass-border));
  border-left: 3px solid var(--el-color-warning);
  border-radius: var(--fa-radius-control);
  box-shadow: var(--fa-shadow-bento);

  &--executed {
    border-color: color-mix(in srgb, var(--el-color-success) 35%, var(--fa-glass-border));
    border-left-color: var(--el-color-success);
  }

  &--rejected {
    border-color: var(--fa-glass-border);
    border-left-color: var(--fa-color-text-muted);
  }

  p {
    margin: 0;
    line-height: 1.6;
    overflow-wrap: anywhere;
  }
}

.approval-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}

.approval-summary {
  color: var(--fa-color-text);
}

.approval-changes {
  display: grid;
  gap: 6px;
  padding: 8px 10px;
  margin: 0;
  list-style: none;
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  border-radius: 6px;

  li {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 10px;
    align-items: baseline;
    font-size: 12.5px;
    overflow-wrap: anywhere;
  }
}

.change-field {
  font-weight: 600;
  color: var(--fa-color-text);
}

.change-diff {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.change-before,
.change-after {
  padding: 1px 6px;
  font-size: 12px;
  border-radius: 4px;
}

.change-before {
  color: var(--fa-color-text-muted);
  background: var(--fa-color-surface-raised);
}

.change-after {
  font-weight: 500;
  color: var(--theme-color);
  background: color-mix(in srgb, var(--theme-color) 14%, transparent);
}

.change-arrow {
  color: var(--fa-color-text-muted);
}

.approval-effects {
  display: grid;
  gap: 4px;
  padding-left: 18px;
  margin: 0;
  font-size: 12.5px;
  color: var(--fa-color-text-muted);
}

.approval-meta {
  font-size: 12px;
  color: var(--fa-color-text-muted);
}

.approval-error {
  padding: 6px 10px;
  font-size: 12.5px;
  color: var(--el-color-danger-dark-2);
  background: color-mix(in srgb, var(--el-color-danger) 10%, var(--fa-color-surface));
  border: 1px solid color-mix(in srgb, var(--el-color-danger) 25%, transparent);
  border-radius: 6px;
}

.approval-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 2px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

@media (width <= 640px) {
  .agent-approval-card {
    padding: 10px 12px;
  }

  .approval-actions :deep(.el-button) {
    min-height: 36px;
  }
}
</style>
