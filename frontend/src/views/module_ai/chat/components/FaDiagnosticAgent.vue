<template>
  <ElDrawer
    :model-value="visible"
    append-to-body
    :title="t('ai.diagnosticAgent.drawerTitle')"
    size="min(100vw, 860px)"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="diagnostic-agent">
      <p class="agent-notice">
        {{ t("ai.diagnosticAgent.notice") }}
      </p>

      <section :aria-label="t('ai.diagnosticAgent.historySectionAria')" class="agent-history">
        <label for="agent-history">{{ t("ai.diagnosticAgent.historyLabel") }}</label>
        <div class="agent-row">
          <ElSelect
            id="agent-history"
            :model-value="selectedRunId || undefined"
            :disabled="mutating"
            :loading="loadingRuns"
            fit-input-width
            :placeholder="t('ai.diagnosticAgent.historyPlaceholder')"
            :no-data-text="t('ai.diagnosticAgent.historyEmptyOption')"
            :aria-label="t('ai.diagnosticAgent.historySectionAria')"
            @update:model-value="selectRun"
          >
            <ElOption
              v-for="item in runs"
              :key="item.run_id"
              :value="item.run_id"
              :label="`${statusLabels[item.status]} · ${formatTime(item.created_at)} · ${item.goal}`"
            />
          </ElSelect>
          <ElButton :loading="loadingRuns" :disabled="mutating" @click="loadRuns">
            {{ t("ai.diagnosticAgent.refreshList") }}
          </ElButton>
        </div>
        <p v-if="listError" role="alert" class="agent-error">{{ listError }}</p>
        <p v-else-if="!loadingRuns && !runs.length" class="agent-muted">
          {{ t("ai.diagnosticAgent.emptyRuns") }}
        </p>
      </section>

      <ElForm
        label-position="top"
        :disabled="mutating || !!pendingSubmission"
        @submit.prevent="submit"
      >
        <ElFormItem :label="t('ai.diagnosticAgent.goalLabel')">
          <ElInput
            v-model="goal"
            type="textarea"
            :rows="3"
            :maxlength="4000"
            show-word-limit
            resize="vertical"
            :aria-label="t('ai.diagnosticAgent.goalLabel')"
            :placeholder="t('ai.diagnosticAgent.goalPlaceholder')"
          />
        </ElFormItem>
        <ElFormItem :label="t('ai.diagnosticAgent.knowledgeLabel')">
          <ElSelect
            v-model="knowledgeBaseIds"
            multiple
            filterable
            clearable
            collapse-tags
            collapse-tags-tooltip
            fit-input-width
            :multiple-limit="10"
            :loading="loadingSources"
            :aria-label="t('ai.diagnosticAgent.knowledgeAria')"
            :placeholder="t('ai.diagnosticAgent.knowledgePlaceholder')"
            :no-data-text="t('ai.diagnosticAgent.knowledgeEmpty')"
          >
            <ElOption
              v-for="item in knowledgeBases"
              :key="item.id"
              :value="item.id!"
              :label="item.name"
            />
          </ElSelect>
        </ElFormItem>
        <ElCheckbox
          v-model="useRuntimeLogs"
          :disabled="!canUseRuntimeLogs || loadingSources"
          aria-describedby="agent-log-availability"
        >
          {{ t("ai.diagnosticAgent.queryLogsCheckbox") }}
        </ElCheckbox>
        <p id="agent-log-availability" class="agent-muted">{{ logAvailabilityText }}</p>
        <p v-if="sourceError" role="alert" class="agent-error">{{ sourceError }}</p>
        <ElButton
          v-if="sourceError"
          :loading="loadingSources"
          :disabled="mutating || !!pendingSubmission"
          @click="loadSources"
        >
          {{ t("ai.diagnosticAgent.retryLoadSources") }}
        </ElButton>
        <div class="agent-actions">
          <ElButton
            type="primary"
            native-type="submit"
            :loading="submitting"
            :disabled="!canSubmit"
          >
            {{ t("ai.diagnosticAgent.startDiagnosis") }}
          </ElButton>
          <span v-if="!hasTools" class="agent-muted">{{
            t("ai.diagnosticAgent.needSourceHint")
          }}</span>
          <span v-else-if="isActive" class="agent-muted">{{
            t("ai.diagnosticAgent.waitActiveHint")
          }}</span>
        </div>
      </ElForm>

      <div v-if="submitError" role="alert" class="agent-error">
        <p>{{ submitError }}</p>
        <ElButton v-if="pendingSubmission" :loading="submitting" @click="submit">
          {{ t("ai.diagnosticAgent.retrySubmit") }}
        </ElButton>
      </div>

      <section
        v-if="selectedRunId"
        :aria-label="t('ai.diagnosticAgent.detailAria')"
        class="agent-detail"
      >
        <div class="agent-row agent-detail-heading">
          <h3>{{ t("ai.diagnosticAgent.detailTitle") }}</h3>
          <span v-if="run" role="status" aria-live="polite">
            {{ statusLabels[run.status] }}
          </span>
          <ElButton :loading="refreshing" :disabled="mutating" @click="refreshRun">
            {{
              detailError
                ? t("ai.diagnosticAgent.retryUpdate")
                : t("ai.diagnosticAgent.refreshStatus")
            }}
          </ElButton>
          <ElButton v-if="isActive" :loading="cancelling" :disabled="submitting" @click="cancel">
            {{ t("ai.diagnosticAgent.cancelTask") }}
          </ElButton>
        </div>
        <div v-if="detailError" role="alert" class="agent-error">{{ detailError }}</div>
        <div v-if="cancelError" role="alert" class="agent-error">{{ cancelError }}</div>
        <p v-if="!run && refreshing" role="status" class="agent-muted">
          {{ t("ai.diagnosticAgent.loadingDetail") }}
        </p>
        <template v-if="run">
          <p class="agent-goal">{{ run.goal }}</p>
          <p class="agent-muted">
            {{
              t("ai.diagnosticAgent.runMeta", {
                updatedAt: formatTime(run.updated_at) || "",
                modelCalls: run.model_calls,
                toolCalls: run.tool_calls,
                attempts: run.attempts,
              })
            }}
          </p>
          <p class="agent-muted">
            {{
              t("ai.diagnosticAgent.dataSources", {
                kbCount: run.knowledge_base_ids.length,
                logsSuffix: run.use_runtime_logs ? t("ai.diagnosticAgent.dataSourcesWithLogs") : "",
              })
            }}
          </p>
          <div class="agent-progress" :aria-label="t('ai.diagnosticAgent.progressAria')">
            <div class="agent-stage">
              <span class="agent-muted">{{ t("ai.diagnosticAgent.currentStage") }}</span>
              <strong>{{
                detailError ? t("ai.diagnosticAgent.stageUnknown") : currentStage.label
              }}</strong>
            </div>
            <div class="agent-timing">
              <span
                >{{ t("ai.diagnosticAgent.totalDuration") }}
                <strong data-testid="agent-total-time">{{ totalDuration }}</strong></span
              >
              <span>
                {{
                  isActive
                    ? t("ai.diagnosticAgent.currentStageDuration")
                    : t("ai.diagnosticAgent.lastStageDuration")
                }}
                <strong data-testid="agent-stage-time">{{ stageDuration }}</strong>
              </span>
            </div>
          </div>
          <ol
            v-if="timeline.length"
            class="agent-events"
            :aria-label="t('ai.diagnosticAgent.eventsAria')"
            tabindex="0"
          >
            <li v-for="item in timeline" :key="item.key">
              <article v-if="item.kind === 'tool'" class="agent-tool-card">
                <button
                  type="button"
                  class="agent-tool-toggle"
                  :aria-expanded="expandedTools.has(item.key)"
                  :aria-controls="`agent-${run.run_id}-${item.key}`"
                  @click="toggleTool(item.key)"
                >
                  <span class="agent-tool-heading">
                    <strong>{{
                      t("ai.diagnosticAgent.toolPrefix", {
                        name: toolNames[item.name] || item.name,
                      })
                    }}</strong>
                    <ElTag
                      :type="
                        item.completed ? 'success' : item.interruptedAt ? 'warning' : 'primary'
                      "
                      size="small"
                    >
                      {{
                        item.completed
                          ? t("ai.diagnosticAgent.toolCompleted")
                          : item.interruptedAt
                            ? t("ai.diagnosticAgent.toolInterrupted")
                            : t("ai.diagnosticAgent.toolRunning")
                      }}
                    </ElTag>
                  </span>
                  <span class="agent-tool-meta">
                    <span v-if="typeof item.completed?.data.returned_count === 'number'">
                      {{
                        t("ai.diagnosticAgent.returnedEvidenceCount", {
                          count: item.completed.data.returned_count,
                        })
                      }}
                    </span>
                    <span v-else>{{
                      item.completed
                        ? t("ai.diagnosticAgent.evidenceCountMissing")
                        : t("ai.diagnosticAgent.evidencePending")
                    }}</span>
                    <span>{{
                      t("ai.diagnosticAgent.durationLabel", { duration: toolDuration(item) })
                    }}</span>
                    <span class="agent-tool-action">{{
                      expandedTools.has(item.key)
                        ? t("ai.diagnosticAgent.collapseDetails")
                        : t("ai.diagnosticAgent.expandDetails")
                    }}</span>
                  </span>
                </button>
                <div
                  v-if="expandedTools.has(item.key)"
                  :id="`agent-${run.run_id}-${item.key}`"
                  class="agent-tool-body"
                >
                  <strong>{{ t("ai.diagnosticAgent.queryParamsLabel") }}</strong>
                  <pre>{{ toolArguments(item) }}</pre>
                  <strong>{{ t("ai.diagnosticAgent.resultSummaryLabel") }}</strong>
                  <p>
                    {{
                      item.completed?.message ||
                      (item.interruptedAt
                        ? t("ai.diagnosticAgent.toolInterruptedMsg")
                        : t("ai.diagnosticAgent.toolRunningMsg"))
                    }}
                  </p>
                  <FaCitationList
                    v-if="toolCitations(item).length"
                    :citations="toolCitations(item)"
                    @select="selectedCitation = $event"
                  />
                </div>
              </article>
              <article
                v-else-if="item.kind === 'analysis'"
                class="agent-analysis"
                :aria-label="t('ai.diagnosticAgent.analysisAria')"
              >
                <div class="agent-event-heading">
                  <strong>{{
                    t("ai.diagnosticAgent.analysisHeading", { round: item.modelCall })
                  }}</strong>
                  <span>{{
                    item.state === "streaming"
                      ? t("ai.diagnosticAgent.analysisStreaming")
                      : item.state === "interrupted"
                        ? t("ai.diagnosticAgent.analysisInterrupted")
                        : t("ai.diagnosticAgent.analysisComplete")
                  }}</span>
                </div>
                <p class="agent-muted">
                  {{
                    t("ai.diagnosticAgent.analysisNotice", {
                      prefix:
                        item.state === "streaming"
                          ? t("ai.diagnosticAgent.analysisStreamingPrefix")
                          : "",
                    })
                  }}
                </p>
                <p class="agent-analysis-text">
                  {{ item.text || t("ai.diagnosticAgent.analysisWaiting") }}
                </p>
              </article>
              <article
                v-else-if="item.kind === 'approval'"
                class="agent-approval"
                :aria-label="t('ai.diagnosticAgent.approvalAria')"
              >
                <div class="agent-event-heading">
                  <strong>{{
                    t("ai.diagnosticAgent.approvalHeading", {
                      name: item.preview.title || toolNames[item.tool] || item.tool,
                    })
                  }}</strong>
                  <ElTag :type="approvalState(item).type" size="small">
                    {{ approvalState(item).text }}
                  </ElTag>
                </div>
                <p>{{ item.preview.summary || t("ai.diagnosticAgent.approvalNoSummary") }}</p>
                <ul v-if="item.preview.changes.length" class="agent-approval-changes">
                  <li
                    v-for="(change, index) in item.preview.changes"
                    :key="`${index}-${change.field}`"
                  >
                    <strong>{{ change.field }}</strong>
                    <span>{{ change.before }} → {{ change.after }}</span>
                  </li>
                </ul>
                <p v-if="item.preview.affected_ids.length" class="agent-muted">
                  {{
                    t("ai.diagnosticAgent.affectedIds", {
                      ids: item.preview.affected_ids.join("、"),
                    })
                  }}
                </p>
                <ul v-if="item.preview.side_effects.length" class="agent-approval-effects">
                  <li v-for="effect in item.preview.side_effects" :key="effect">{{ effect }}</li>
                </ul>
                <div v-if="canDecide(item)" class="agent-actions">
                  <ElButton
                    type="primary"
                    :disabled="!canApprove(item)"
                    :loading="decidingApproval === item.approvalId"
                    @click="decide(item, 'approve')"
                  >
                    {{ t("ai.diagnosticAgent.approveExecute") }}
                  </ElButton>
                  <ElButton :disabled="!!decidingApproval" @click="decide(item, 'reject')">
                    {{ t("ai.diagnosticAgent.reject") }}
                  </ElButton>
                </div>
                <p v-if="item.decidedAt" class="agent-muted">
                  {{
                    t("ai.diagnosticAgent.approvalTime", {
                      time: formatTime(item.decidedAt) || "",
                    })
                  }}
                </p>
              </article>
              <template v-else>
                <div class="agent-event-heading">
                  <strong>{{
                    eventLabels[item.event.type] || t("ai.diagnosticAgent.eventFallback")
                  }}</strong>
                  <time :datetime="item.event.created_at">{{
                    formatTime(item.event.created_at)
                  }}</time>
                </div>
                <p>{{ item.event.message }}</p>
              </template>
            </li>
          </ol>
          <p v-else class="agent-muted">
            {{
              t("ai.diagnosticAgent.noEvents", {
                suffix: isActive
                  ? t("ai.diagnosticAgent.noEventsActiveSuffix")
                  : t("ai.diagnosticAgent.noEventsIdleSuffix"),
              })
            }}
          </p>
          <p v-if="approvalError" role="alert" class="agent-error">{{ approvalError }}</p>
          <p v-if="run.status === 'failed'" role="alert" class="agent-error">
            {{ run.error || t("ai.diagnosticAgent.failedFallback") }}
          </p>
          <p v-if="run.status === 'cancelled'" role="status" class="agent-muted">
            {{ t("ai.diagnosticAgent.cancelledNotice") }}
          </p>
          <p
            v-if="run.status === 'awaiting_approval' && !detailError"
            role="status"
            class="agent-muted"
          >
            {{ t("ai.diagnosticAgent.awaitingApprovalNotice") }}
          </p>
          <section
            v-if="run.result !== null"
            :aria-label="t('ai.diagnosticAgent.resultAria')"
            class="agent-result"
          >
            <div class="agent-row agent-detail-heading">
              <h3>{{ t("ai.diagnosticAgent.resultTitle") }}</h3>
              <FaCopyButton
                v-if="run.result"
                :text="run.result"
                :aria-label="t('ai.diagnosticAgent.copyResultAria')"
              >
                <ElIcon><CopyDocument /></ElIcon>
                <span>{{ t("ai.diagnosticAgent.copyResult") }}</span>
              </FaCopyButton>
            </div>
            <FaMarkdownRenderer :content="run.result" />
          </section>
          <p
            v-else-if="run.status === 'succeeded' && !refreshing && !detailError"
            class="agent-muted"
          >
            {{ t("ai.diagnosticAgent.noResultBody") }}
          </p>
          <section
            v-if="run.status === 'succeeded' || run.citations.length"
            :aria-label="t('ai.diagnosticAgent.citationsAria')"
          >
            <h3>{{ t("ai.diagnosticAgent.citationsTitle") }}</h3>
            <FaCitationList :citations="run.citations" @select="selectedCitation = $event" />
          </section>
        </template>
      </section>
    </div>
    <ElDialog
      :model-value="visible && !!selectedCitation"
      append-to-body
      :title="t('ai.diagnosticAgent.citationDialogTitle')"
      width="min(92vw, 640px)"
      @update:model-value="selectedCitation = null"
    >
      <h3>{{ selectedCitation?.title }}</h3>
      <p class="agent-citation">
        {{ selectedCitation?.snippet || t("ai.diagnosticAgent.citationNoSnippet") }}
      </p>
    </ElDialog>
  </ElDrawer>
</template>

<script setup lang="ts">
import { computed, onActivated, onDeactivated, onUnmounted, ref, watch } from "vue";
import { CopyDocument } from "@element-plus/icons-vue";
import AiAgentAPI, {
  AgentSubmissionRejected,
  type AgentRun,
  type AgentRunCreate,
} from "@/api/module_ai/agent";
import AiChatAPI from "@/api/module_ai/chat";
import { isHttpError } from "@/utils/http";
import KnowledgeAPI, { type KnowledgeBase } from "@/api/module_ai/knowledge";
import FaCitationList from "@/views/module_ai/components/FaCitationList.vue";
import FaMarkdownRenderer from "@/components/others/fa-markdown-renderer/index.vue";
import FaCopyButton from "@/components/others/fa-copy-button/index.vue";
import { t } from "@/locales";
import type { ChatCitation } from "../types";
import {
  agentDuration,
  agentTimeline,
  agentTimestamp,
  toolArguments,
  toolCitations,
  type AgentApprovalCard,
  type AgentToolCard,
} from "./diagnosticAgentTimeline";

const props = defineProps<{ modelValue: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();
const pageActive = ref(true);
const visible = computed(() => props.modelValue && pageActive.value);
const goal = ref("");
const knowledgeBaseIds = ref<number[]>([]);
const useRuntimeLogs = ref(false);
const knowledgeBases = ref<KnowledgeBase[]>([]);
const canUseRuntimeLogs = ref(false);
const writeTools = ref<string[]>([]);
const logAvailabilityState = ref<"checking" | "error" | "enabled" | "disabled">("checking");
const logAvailabilityText = computed(() => {
  if (logAvailabilityState.value === "error") return t("ai.diagnosticAgent.logLoadFailedLong");
  if (logAvailabilityState.value === "enabled") return t("ai.diagnosticAgent.logAvailable");
  if (logAvailabilityState.value === "disabled") return t("ai.diagnosticAgent.logUnavailable");
  return t("ai.diagnosticAgent.logChecking");
});
const loadingSources = ref(false);
const sourceErrors = ref<{ kb: boolean; writeTools: boolean; logs: boolean }>({
  kb: false,
  writeTools: false,
  logs: false,
});
const sourceError = computed(() =>
  [
    sourceErrors.value.kb ? t("ai.diagnosticAgent.kbLoadFailed") : "",
    sourceErrors.value.writeTools ? t("ai.diagnosticAgent.writeToolsLoadFailed") : "",
    sourceErrors.value.logs ? t("ai.diagnosticAgent.logLoadFailedShort") : "",
  ]
    .filter(Boolean)
    .join(" ")
);
const runs = ref<AgentRun[]>([]);
const loadingRuns = ref(false);
const listErrorState = ref(false);
const listError = computed(() =>
  listErrorState.value ? t("ai.diagnosticAgent.listLoadFailed") : ""
);
const selectedRunId = ref("");
const run = ref<AgentRun | null>(null);
const selectedCitation = ref<ChatCitation | null>(null);
const refreshing = ref(false);
const detailErrorState = ref(false);
const detailError = computed(() =>
  detailErrorState.value ? t("ai.diagnosticAgent.detailLoadFailed") : ""
);
const submitting = ref(false);
const pendingSubmission = ref<AgentRunCreate | null>(null);
const submitErrorInfo = ref<
  { kind: "none" } | { kind: "rejected"; message: string } | { kind: "unconfirmed" }
>({
  kind: "none",
});
const submitError = computed(() => {
  if (submitErrorInfo.value.kind === "rejected") {
    return t("ai.diagnosticAgent.submitRejected", { message: submitErrorInfo.value.message });
  }
  if (submitErrorInfo.value.kind === "unconfirmed") {
    return t("ai.diagnosticAgent.submitUnconfirmed");
  }
  return "";
});
const cancelling = ref(false);
const cancelErrorState = ref(false);
const cancelError = computed(() =>
  cancelErrorState.value ? t("ai.diagnosticAgent.cancelUnconfirmed") : ""
);
const decidingApproval = ref("");
const approvalErrorInfo = ref<
  { kind: "none" } | { kind: "custom"; message: string } | { kind: "unconfirmed" }
>({
  kind: "none",
});
const approvalError = computed(() => {
  if (approvalErrorInfo.value.kind === "custom") return approvalErrorInfo.value.message;
  if (approvalErrorInfo.value.kind === "unconfirmed")
    return t("ai.diagnosticAgent.approvalUnconfirmed");
  return "";
});
// 只有确定性的业务拒绝（4xx）才锁定批准；网络或服务端故障应当允许重试。
const approvalConflict = ref(false);
const mutating = computed(() => submitting.value || cancelling.value);
const isActive = computed(
  () => run.value && ["pending", "running", "awaiting_approval"].includes(run.value.status)
);
const eventCursor = computed(() => run.value?.events.at(-1)?.seq || 0);
const needsPolling = computed(
  () => isActive.value || (run.value && run.value.last_seq > eventCursor.value)
);
const hasTools = computed(
  () =>
    knowledgeBaseIds.value.length > 0 ||
    (useRuntimeLogs.value && canUseRuntimeLogs.value) ||
    writeTools.value.length > 0
);
const canSubmit = computed(
  () =>
    visible.value &&
    !mutating.value &&
    !loadingSources.value &&
    !refreshing.value &&
    !pendingSubmission.value &&
    !isActive.value &&
    !!goal.value.trim() &&
    goal.value.trim().length <= 4000 &&
    knowledgeBaseIds.value.length <= 10 &&
    hasTools.value
);

const statusLabels = computed<Record<AgentRun["status"], string>>(() => ({
  pending: t("ai.diagnosticAgent.statusPending"),
  running: t("ai.diagnosticAgent.statusRunning"),
  awaiting_approval: t("ai.diagnosticAgent.statusAwaitingApproval"),
  succeeded: t("ai.diagnosticAgent.statusSucceeded"),
  failed: t("ai.diagnosticAgent.statusFailed"),
  cancelled: t("ai.diagnosticAgent.statusCancelled"),
}));
const eventLabels = computed<Record<string, string>>(() => ({
  started: t("ai.diagnosticAgent.eventStarted"),
  model_call: t("ai.diagnosticAgent.eventModelCall"),
  tool_started: t("ai.diagnosticAgent.eventToolStarted"),
  tool_completed: t("ai.diagnosticAgent.eventToolCompleted"),
  recovering: t("ai.diagnosticAgent.eventRecovering"),
  approval_required: t("ai.diagnosticAgent.eventApprovalRequired"),
  approval_approved: t("ai.diagnosticAgent.eventApprovalApproved"),
  approval_rejected: t("ai.diagnosticAgent.eventApprovalRejected"),
  approval_executed: t("ai.diagnosticAgent.eventApprovalExecuted"),
  succeeded: t("ai.diagnosticAgent.eventSucceeded"),
  failed: t("ai.diagnosticAgent.eventFailed"),
  cancelled: t("ai.diagnosticAgent.eventCancelled"),
}));
const toolNames = computed<Record<string, string>>(() => ({
  query_runtime_logs: t("ai.diagnosticAgent.toolRuntimeLogs"),
  search_knowledge: t("ai.diagnosticAgent.toolSearchKnowledge"),
}));
const formatTime = (value: string) => value.replace("T", " ").split(".")[0];
const expandedTools = ref(new Set<string>());
const now = ref(Date.now());
const timeline = computed(() => (run.value ? agentTimeline(run.value) : []));
const runEnd = computed(() => {
  if (!run.value) return null;
  if (isActive.value) return now.value;
  const terminal = run.value.events.find((event) =>
    ["succeeded", "failed", "cancelled"].includes(event.type)
  );
  return agentTimestamp(terminal?.created_at || run.value.updated_at);
});
const currentStage = computed(() => {
  const stages: Record<string, string> = {
    started: t("ai.diagnosticAgent.stageStarted"),
    recovering: t("ai.diagnosticAgent.stageRecovering"),
    model_call: t("ai.diagnosticAgent.stageModelCall"),
    tool_started: t("ai.diagnosticAgent.stageToolStarted"),
    tool_completed: t("ai.diagnosticAgent.stageToolCompleted"),
    approval_required: t("ai.diagnosticAgent.stageApprovalRequired"),
  };
  const event = run.value?.events.findLast((item) => stages[item.type]);
  return {
    label:
      !isActive.value && run.value
        ? statusLabels.value[run.value.status]
        : event?.type === "tool_started"
          ? t("ai.diagnosticAgent.stageQueryingTool", {
              tool:
                toolNames.value[String(event.data.name)] ||
                t("ai.diagnosticAgent.stageEvidenceFallback"),
            })
          : (event && stages[event.type]) ||
            (run.value ? statusLabels.value[run.value.status] : ""),
    startedAt: event?.created_at || run.value?.created_at,
  };
});
const totalDuration = computed(() => agentDuration(run.value?.created_at, runEnd.value));
const stageDuration = computed(() => agentDuration(currentStage.value.startedAt, runEnd.value));

function toggleTool(key: string) {
  const next = new Set(expandedTools.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  expandedTools.value = next;
}

function toolDuration(card: AgentToolCard) {
  const end = card.completed?.created_at || card.interruptedAt;
  return agentDuration(card.started?.created_at, end ? agentTimestamp(end) : runEnd.value);
}

let viewGeneration = 0;
let sourceGeneration = 0;
let detailGeneration = 0;
let pollTimer: ReturnType<typeof setTimeout> | undefined;
let detailController: AbortController | undefined;
let listController: AbortController | undefined;
let disposed = false;
let clockTimer: ReturnType<typeof setTimeout> | undefined;

function stopClock() {
  clearTimeout(clockTimer);
  clockTimer = undefined;
}

watch(
  [visible, isActive, detailError, selectedRunId],
  () => {
    stopClock();
    if (!visible.value || !isActive.value || detailError.value) return;
    const tick = () => {
      now.value = Date.now();
      clockTimer = setTimeout(tick, 1000);
    };
    tick();
  },
  { flush: "sync" }
);

function stopPolling() {
  detailGeneration++;
  clearTimeout(pollTimer);
  detailController?.abort();
  refreshing.value = false;
}

function summary(incoming: AgentRun): AgentRun {
  return { ...incoming, result: null, citations: [], events: [] };
}

function clearEvidence() {
  if (run.value) run.value = summary(run.value);
  selectedCitation.value = null;
  expandedTools.value = new Set();
}

function mergeRun(incoming: AgentRun) {
  const previous = run.value?.run_id === incoming.run_id ? run.value : null;
  const events = [
    ...new Map(
      [...(previous?.events || []), ...incoming.events].map((event) => [event.seq, event])
    ).values(),
  ].sort((a, b) => a.seq - b.seq);
  run.value = {
    ...incoming,
    events,
    last_seq: Math.max(previous?.last_seq || 0, incoming.last_seq),
  };
  runs.value = [
    summary(run.value),
    ...runs.value.filter((item) => item.run_id !== incoming.run_id),
  ].slice(0, 20);
}

async function loadSources() {
  const generation = viewGeneration;
  const sourceRequest = ++sourceGeneration;
  loadingSources.value = true;
  sourceErrors.value = { kb: false, writeTools: false, logs: false };
  const [knowledge, logs, capabilities] = await Promise.allSettled([
    KnowledgeAPI.optionselect(),
    AiChatAPI.getRuntimeLogStatus(),
    AiAgentAPI.capabilities(),
  ]);
  if (
    disposed ||
    !visible.value ||
    generation !== viewGeneration ||
    sourceRequest !== sourceGeneration
  )
    return;
  loadingSources.value = false;
  if (knowledge.status === "fulfilled") {
    knowledgeBases.value = knowledge.value.data.data.filter((item) => item.id != null);
    knowledgeBaseIds.value = knowledgeBaseIds.value.filter((id) =>
      knowledgeBases.value.some((item) => item.id === id)
    );
  } else {
    knowledgeBases.value = [];
    knowledgeBaseIds.value = [];
    sourceErrors.value.kb = true;
  }
  writeTools.value =
    capabilities.status === "fulfilled" ? capabilities.value.data.data.write_tools : [];
  if (capabilities.status === "rejected") {
    sourceErrors.value.writeTools = true;
  }
  canUseRuntimeLogs.value =
    logs.status === "fulfilled" && logs.value.data.data.can_query && logs.value.data.data.enabled;
  if (!canUseRuntimeLogs.value) useRuntimeLogs.value = false;
  logAvailabilityState.value =
    logs.status === "rejected" ? "error" : canUseRuntimeLogs.value ? "enabled" : "disabled";
  if (logs.status === "rejected") {
    sourceErrors.value.logs = true;
  }
}

async function loadRuns() {
  const generation = viewGeneration;
  listController?.abort();
  const controller = new AbortController();
  listController = controller;
  loadingRuns.value = true;
  listErrorState.value = false;
  try {
    const response = await AiAgentAPI.listRuns(20, controller.signal);
    if (disposed || !visible.value || generation !== viewGeneration || controller.signal.aborted)
      return;
    runs.value = response.data.data.map(summary);
  } catch {
    if (disposed || generation !== viewGeneration || controller.signal.aborted) return;
    listErrorState.value = true;
  } finally {
    if (!disposed && generation === viewGeneration && !controller.signal.aborted)
      loadingRuns.value = false;
  }
}

async function selectRun(id: string) {
  if (mutating.value) return;
  stopPolling();
  selectedRunId.value = id;
  run.value = null;
  expandedTools.value = new Set();
  selectedCitation.value = null;
  cancelErrorState.value = false;
  approvalErrorInfo.value = { kind: "none" };
  approvalConflict.value = false;
  await refreshRun();
}

async function refreshRun() {
  if (!visible.value || !selectedRunId.value || refreshing.value || mutating.value) return;
  clearTimeout(pollTimer);
  const generation = detailGeneration;
  const id = selectedRunId.value;
  const controller = new AbortController();
  detailController = controller;
  refreshing.value = true;
  detailErrorState.value = false;
  try {
    const response = await AiAgentAPI.getRun(id, eventCursor.value, controller.signal);
    if (disposed || !visible.value || generation !== detailGeneration) return;
    mergeRun(response.data.data);
    // 审批失败的原因要留到任务状态真正变化为止，否则用户会反复撞同一个 409。
    if (response.data.data.status !== "awaiting_approval") {
      approvalErrorInfo.value = { kind: "none" };
      approvalConflict.value = false;
    }
  } catch {
    if (disposed || !visible.value || generation !== detailGeneration) return;
    clearEvidence();
    detailErrorState.value = true;
  } finally {
    if (!disposed && visible.value && generation === detailGeneration) {
      refreshing.value = false;
      if (needsPolling.value && !detailErrorState.value) pollTimer = setTimeout(refreshRun, 1500);
    }
  }
}

async function submit() {
  if (!visible.value || mutating.value || (!pendingSubmission.value && !canSubmit.value)) return;
  const generation = viewGeneration;
  if (!pendingSubmission.value) {
    pendingSubmission.value = {
      request_id:
        crypto.randomUUID?.() ||
        Array.from(crypto.getRandomValues(new Uint32Array(4)), (value) =>
          value.toString(16).padStart(8, "0")
        ).join(""),
      goal: goal.value.trim(),
      knowledge_base_ids: [...knowledgeBaseIds.value],
      use_runtime_logs: useRuntimeLogs.value && canUseRuntimeLogs.value,
    };
  }
  submitting.value = true;
  submitErrorInfo.value = { kind: "none" };
  stopPolling();
  try {
    const response = await AiAgentAPI.createRun(pendingSubmission.value);
    if (disposed) return;
    selectedRunId.value = response.data.data.run_id;
    run.value = null;
    expandedTools.value = new Set();
    selectedCitation.value = null;
    mergeRun(
      visible.value && generation === viewGeneration
        ? response.data.data
        : summary(response.data.data)
    );
    pendingSubmission.value = null;
    detailErrorState.value = false;
    cancelErrorState.value = false;
  } catch (error) {
    if (!disposed) {
      if (error instanceof AgentSubmissionRejected) {
        pendingSubmission.value = null;
        submitErrorInfo.value = { kind: "rejected", message: error.message };
      } else {
        submitErrorInfo.value = { kind: "unconfirmed" };
      }
    }
  } finally {
    if (!disposed) {
      submitting.value = false;
      if (visible.value && needsPolling.value) await refreshRun();
    }
  }
}

function approvalState(item: AgentApprovalCard) {
  if (item.status === "rejected")
    return { text: t("ai.diagnosticAgent.approvalRejectedState"), type: "info" as const };
  if (item.status === "executed")
    return { text: t("ai.diagnosticAgent.approvalExecutedState"), type: "success" as const };
  if (item.status === "approved")
    return { text: t("ai.diagnosticAgent.approvalApprovedState"), type: "primary" as const };
  if (run.value?.status === "cancelled")
    return { text: t("ai.diagnosticAgent.approvalCancelledState"), type: "info" as const };
  if (run.value?.status === "awaiting_approval")
    return { text: t("ai.diagnosticAgent.approvalPendingState"), type: "warning" as const };
  return { text: t("ai.diagnosticAgent.approvalIdleState"), type: "info" as const };
}

function canDecide(item: AgentApprovalCard) {
  return (
    visible.value &&
    !!run.value &&
    run.value.status === "awaiting_approval" &&
    item.status === "pending" &&
    !mutating.value &&
    !decidingApproval.value
  );
}

// 批准失败后只拦住批准：拒绝是跳出失效预览最轻的出口，不能被一起禁用。
function canApprove(item: AgentApprovalCard) {
  return canDecide(item) && !approvalConflict.value;
}

async function decide(item: AgentApprovalCard, decision: "approve" | "reject") {
  if (!canDecide(item) || !run.value) return;
  if (decision === "approve" && !canApprove(item)) return;
  const id = run.value.run_id;
  decidingApproval.value = item.approvalId;
  approvalErrorInfo.value = { kind: "none" };
  approvalConflict.value = false;
  stopPolling();
  try {
    await AiAgentAPI.decideApproval(id, item.approvalId, decision);
  } catch (error) {
    if (!disposed && selectedRunId.value === id) {
      approvalErrorInfo.value =
        isHttpError(error) && error.message
          ? { kind: "custom", message: error.message }
          : { kind: "unconfirmed" };
      // 拦截器把业务码放进 error.code（默认是 1），真实 HTTP 状态在响应体 status_code 里。
      // 只有确定性的 4xx 才锁定批准；拿不到真实状态时保持可重试。
      const status = isHttpError(error)
        ? (error.data as { status_code?: number } | undefined)?.status_code
        : undefined;
      approvalConflict.value = typeof status === "number" && status >= 400 && status < 500;
    }
  } finally {
    if (!disposed) {
      decidingApproval.value = "";
      if (visible.value && selectedRunId.value === id) await refreshRun();
    }
  }
}

async function cancel() {
  if (!run.value || !isActive.value || mutating.value || !visible.value) return;
  const generation = viewGeneration;
  const id = run.value.run_id;
  cancelling.value = true;
  cancelErrorState.value = false;
  stopPolling();
  try {
    const response = await AiAgentAPI.cancelRun(id);
    if (!disposed && selectedRunId.value === id)
      mergeRun(
        visible.value && generation === viewGeneration
          ? response.data.data
          : summary(response.data.data)
      );
  } catch {
    if (!disposed && selectedRunId.value === id) {
      cancelErrorState.value = true;
    }
  } finally {
    if (!disposed) {
      cancelling.value = false;
      if (visible.value && selectedRunId.value === id) await refreshRun();
    }
  }
}

watch(
  visible,
  (open) => {
    viewGeneration++;
    stopPolling();
    listController?.abort();
    selectedCitation.value = null;
    if (open) {
      void loadSources();
      void loadRuns();
      void refreshRun();
    } else clearEvidence();
  },
  { immediate: true }
);
onDeactivated(() => {
  pageActive.value = false;
  emit("update:modelValue", false);
});
onActivated(() => {
  pageActive.value = true;
});
onUnmounted(() => {
  disposed = true;
  stopClock();
  viewGeneration++;
  stopPolling();
  listController?.abort();
});
</script>

<style scoped lang="scss">
.diagnostic-agent {
  display: grid;
  gap: 20px;
  min-width: 0;
  color: var(--fa-color-text);
  overflow-wrap: anywhere;

  h3,
  p {
    margin: 0;
  }

  h3 {
    font-size: 15px;
  }
}

.agent-notice,
.agent-detail {
  padding: 16px;
  background: var(--fa-color-surface);
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-control);
}

.agent-notice,
.agent-muted,
.agent-error {
  font-size: 13px;
  line-height: 1.7;
}

.agent-muted {
  color: var(--fa-color-text-muted);
}

.agent-error {
  color: var(--el-color-danger);
}

.agent-history,
.agent-detail,
.agent-result {
  display: grid;
  gap: 12px;
  min-width: 0;
}

.agent-row,
.agent-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  min-width: 0;
}

.agent-row :deep(.el-select) {
  flex: 1;
  min-width: 0;
}

.agent-actions {
  flex-wrap: wrap;
  margin-top: 16px;
}

.agent-detail-heading {
  flex-wrap: wrap;

  h3 {
    margin-right: auto;
  }

  :deep(.el-button) {
    margin: 0;
  }
}

.agent-goal,
.agent-citation,
.agent-analysis-text {
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.agent-progress {
  display: grid;
  gap: 8px;
  padding: 12px;
  background: var(--fa-color-surface-raised);
  border: 1px solid var(--fa-color-border);
  border-left: 3px solid var(--theme-color);
  border-radius: var(--fa-radius-control);
}

.agent-stage,
.agent-timing,
.agent-tool-heading,
.agent-tool-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
}

.agent-stage strong {
  color: var(--fa-color-text);
}

.agent-timing {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--fa-color-text-muted);
}

.agent-tool-card,
.agent-analysis,
.agent-approval {
  min-width: 0;
  background: var(--fa-color-surface);
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-control);
}

.agent-tool-toggle {
  display: grid;
  gap: 8px;
  width: 100%;
  padding: 12px;
  font: inherit;
  color: inherit;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: inherit;

  &:focus-visible {
    outline: 2px solid var(--theme-color);
    outline-offset: 2px;
  }
}

.agent-tool-meta {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--fa-color-text-muted);
}

.agent-tool-action {
  margin-left: auto;
  color: var(--theme-color);
}

.agent-tool-body,
.agent-analysis,
.agent-approval {
  display: grid;
  gap: 8px;
  padding: 12px;
  font-size: 13px;
}

.agent-approval {
  border-color: var(--el-color-warning-light-5);
}

.agent-approval-changes,
.agent-approval-effects {
  display: grid;
  gap: 4px;
  padding-left: 18px;
  margin: 0;
}

.agent-tool-body {
  border-top: 1px solid var(--fa-color-border);

  pre {
    max-height: 200px;
    padding: 10px;
    margin: 0;
    overflow: auto;
    font-size: 12px;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
    background: var(--fa-color-canvas);
    border-radius: var(--fa-radius-control);
  }
}

.agent-events {
  display: grid;
  gap: 12px;
  max-height: 320px;
  padding-left: 24px;
  margin: 0;
  overflow-y: auto;

  li {
    padding-left: 4px;
  }
}

.agent-event-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: space-between;
  font-size: 13px;

  time {
    color: var(--fa-color-text-muted);
  }
}

.agent-result {
  overflow-x: auto;
}

.agent-citation {
  max-height: 60vh;
  overflow-y: auto;
}

@media (width <= 640px) {
  .agent-notice,
  .agent-detail {
    padding: 12px;
  }

  .agent-row {
    flex-wrap: wrap;
  }

  .agent-history .agent-row :deep(.el-select) {
    flex-basis: 100%;
  }

  .agent-events {
    padding-left: 18px;
  }

  .agent-tool-meta {
    gap: 6px 12px;
  }

  .agent-tool-action {
    flex-basis: 100%;
    margin-left: 0;
  }

  .diagnostic-agent :deep(.el-button),
  .diagnostic-agent :deep(.el-checkbox) {
    min-height: 44px;
  }
}
</style>
