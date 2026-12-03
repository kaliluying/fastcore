<template>
  <div class="fa-ai-process-status" aria-live="polite">
    <template v-if="stage !== 'idle' && stageLabel">
      <Icon :icon="stageIcon" class="fa-ai-process-status__icon" />
      <span class="fa-ai-process-status__label">{{ stageLabel }}</span>
      <span v-if="elapsedSeconds !== undefined" class="fa-ai-process-status__elapsed">
        {{ t("ai.processStatus.elapsedSeconds", { seconds: elapsedSeconds }) }}
      </span>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { Icon } from "@iconify/vue";
import { t } from "@/locales";
import type { ChatProcessStage } from "../chat/types";

defineOptions({ name: "FaAiProcessStatus" });

const props = defineProps<{ stage: ChatProcessStage; elapsedSeconds?: number }>();

const stageConfig = computed<Record<ChatProcessStage, { label: string; icon: string }>>(() => ({
  idle: { label: "", icon: "" },
  preparing: { label: t("ai.processStatus.preparing"), icon: "ri:time-line" },
  routing: { label: t("ai.processStatus.routing"), icon: "ri:route-line" },
  querying_logs: { label: t("ai.processStatus.queryingLogs"), icon: "ri:search-eye-line" },
  analyzing: { label: t("ai.processStatus.analyzing"), icon: "svg-spinners:3-dots-fade" },
  retrieving: { label: t("ai.processStatus.retrieving"), icon: "ri:search-eye-line" },
  reranking: { label: t("ai.processStatus.reranking"), icon: "ri:sort-desc" },
  generating: { label: t("ai.processStatus.generating"), icon: "svg-spinners:3-dots-fade" },
  complete: { label: t("ai.processStatus.complete"), icon: "ri:check-line" },
  error: { label: t("ai.processStatus.error"), icon: "ri:error-warning-line" },
}));

const stageLabel = computed(() => stageConfig.value[props.stage]?.label ?? "");
const stageIcon = computed(() => stageConfig.value[props.stage]?.icon ?? "");
</script>

<style scoped lang="scss">
.fa-ai-process-status {
  display: flex;
  gap: 6px;
  align-items: center;
  min-height: 24px;
  font-size: 13px;
  color: var(--el-text-color-secondary);

  &__icon {
    font-size: 16px;
  }

  &__label {
    line-height: 1.5;
  }

  &__elapsed {
    margin-left: auto;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
}
</style>
