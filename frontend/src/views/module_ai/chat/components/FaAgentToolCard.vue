<template>
  <article class="agent-tool-card" :data-tool-name="card.name">
    <button
      type="button"
      class="agent-tool-toggle"
      :aria-expanded="expanded"
      :aria-controls="bodyId"
      @click="expanded = !expanded"
    >
      <span class="agent-tool-heading">
        <strong>{{
          t("ai.diagnosticAgent.toolPrefix", {
            name: toolDisplayName,
          })
        }}</strong>
        <ElTag :type="statusTagType" size="small">
          {{ statusLabel }}
        </ElTag>
      </span>
      <span class="agent-tool-meta">
        <span v-if="typeof card.completed?.data.returned_count === 'number'">
          {{
            t("ai.diagnosticAgent.returnedEvidenceCount", {
              count: card.completed.data.returned_count,
            })
          }}
        </span>
        <span v-else>{{
          card.completed
            ? t("ai.diagnosticAgent.evidenceCountMissing")
            : t("ai.diagnosticAgent.evidencePending")
        }}</span>
        <span>{{ t("ai.diagnosticAgent.durationLabel", { duration }) }}</span>
        <span class="agent-tool-action">{{
          expanded ? t("ai.diagnosticAgent.collapseDetails") : t("ai.diagnosticAgent.expandDetails")
        }}</span>
      </span>
    </button>
    <div v-if="expanded" :id="bodyId" class="agent-tool-body">
      <strong>{{ t("ai.diagnosticAgent.queryParamsLabel") }}</strong>
      <pre>{{ formattedArgs }}</pre>
      <strong>{{ t("ai.diagnosticAgent.resultSummaryLabel") }}</strong>
      <p>{{ summaryText }}</p>
      <FaCitationList
        v-if="citations.length"
        :citations="citations"
        @select="emit('select-citation', $event)"
      />
    </div>
  </article>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import FaCitationList from "@/views/module_ai/components/FaCitationList.vue";
import { t } from "@/locales";
import type { ChatCitation } from "../types";
import {
  agentDuration,
  agentTimestamp,
  toolArguments,
  toolCitations,
  type AgentToolCard,
} from "./diagnosticAgentTimeline";

defineOptions({ name: "FaAgentToolCard" });

interface Props {
  card: AgentToolCard;
  runId?: string;
  runEnd?: number | null;
}

const props = defineProps<Props>();
const emit = defineEmits<{ "select-citation": [citation: ChatCitation] }>();

const expanded = ref(false);

const bodyId = computed(() => `chat-agent-${props.runId || "inline"}-${props.card.key}`);

const toolDisplayName = computed(() => {
  const names: Record<string, string> = {
    query_runtime_logs: t("ai.diagnosticAgent.toolRuntimeLogs"),
    search_knowledge: t("ai.diagnosticAgent.toolSearchKnowledge"),
  };
  return names[props.card.name] || props.card.name;
});

const statusTagType = computed(() => {
  if (props.card.completed) return "success";
  if (props.card.interruptedAt) return "warning";
  return "primary";
});

const statusLabel = computed(() => {
  if (props.card.completed) return t("ai.diagnosticAgent.toolCompleted");
  if (props.card.interruptedAt) return t("ai.diagnosticAgent.toolInterrupted");
  return t("ai.diagnosticAgent.toolRunning");
});

const duration = computed(() => {
  const end = props.card.completed?.created_at || props.card.interruptedAt;
  return agentDuration(
    props.card.started?.created_at,
    end ? agentTimestamp(end) : (props.runEnd ?? Date.now())
  );
});

const formattedArgs = computed(() => toolArguments(props.card));
const citations = computed(() => toolCitations(props.card));

const summaryText = computed(
  () =>
    props.card.completed?.message ||
    (props.card.interruptedAt
      ? t("ai.diagnosticAgent.toolInterruptedMsg")
      : t("ai.diagnosticAgent.toolRunningMsg"))
);
</script>

<style scoped lang="scss">
.agent-tool-card {
  width: 100%;
  min-width: 0;
  overflow: hidden;
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  border-radius: var(--fa-radius-control);
  box-shadow: var(--fa-shadow-bento);
}

.agent-tool-toggle {
  display: grid;
  gap: 6px;
  width: 100%;
  padding: 10px 12px;
  font: inherit;
  font-size: 13px;
  color: var(--fa-color-text);
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: inherit;
  transition: background-color var(--fa-motion-control);

  &:hover {
    background: color-mix(in srgb, var(--theme-color) 6%, transparent);
  }

  &:focus-visible {
    outline: 2px solid var(--theme-color);
    outline-offset: -2px;
  }
}

.agent-tool-heading,
.agent-tool-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
}

.agent-tool-meta {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--fa-color-text-muted);
}

.agent-tool-action {
  margin-left: auto;
  font-weight: 500;
  color: var(--theme-color);
}

.agent-tool-body {
  display: grid;
  gap: 8px;
  padding: 10px 12px 12px;
  font-size: 12.5px;
  color: var(--fa-color-text);
  border-top: 1px solid var(--fa-glass-border);

  p {
    margin: 0;
    line-height: 1.6;
    overflow-wrap: anywhere;
  }

  pre {
    max-height: 180px;
    padding: 8px 10px;
    margin: 0;
    overflow: auto;
    font-size: 12px;
    line-height: 1.5;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
    background: var(--fa-color-surface-raised);
    border: 1px solid var(--fa-glass-border);
    border-radius: 6px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .agent-tool-toggle {
    transition: none;
  }
}

@media (width <= 640px) {
  .agent-tool-toggle {
    min-height: 44px;
    padding: 10px;
  }

  .agent-tool-action {
    flex-basis: 100%;
    margin-left: 0;
  }
}
</style>
