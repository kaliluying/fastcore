<template>
  <ElCard shadow="never" class="quality-panel">
    <ElTabs v-model="tab">
      <ElTabPane :label="t('ai.qualityPanel.evalTab')" name="evaluation">
        <p>
          {{ t("ai.qualityPanel.evalDesc") }}
        </p>
        <ElForm :label-position="isNarrow ? 'top' : 'right'" label-width="90px">
          <ElFormItem :label="t('ai.qualityPanel.evalNameLabel')"
            ><ElInput
              v-model="name"
              maxlength="100"
              :placeholder="t('ai.qualityPanel.evalNamePlaceholder')"
          /></ElFormItem>
          <ElFormItem :label="t('ai.qualityPanel.kbLabel')"
            ><ElSelect v-model="baseIds" multiple :aria-label="t('ai.qualityPanel.kbAria')"
              ><ElOption
                v-for="base in bases"
                :key="base.id"
                :label="base.name"
                :value="base.id!" /></ElSelect
          ></ElFormItem>
          <ElFormItem :label="t('ai.qualityPanel.topKLabel')"
            ><ElInputNumber v-model="topK" :min="1" :max="20"
          /></ElFormItem>
          <ElFormItem :label="t('ai.qualityPanel.datasetLabel')">
            <ElInput
              v-model="datasetText"
              type="textarea"
              :rows="8"
              :aria-label="t('ai.qualityPanel.datasetAria')"
              :placeholder="t('ai.qualityPanel.datasetPlaceholder')"
            />
          </ElFormItem>
          <p class="quality-hint">
            {{ t("ai.qualityPanel.datasetHint") }}
          </p>
          <ElButton type="primary" :loading="running" @click="evaluate">{{
            t("ai.qualityPanel.runEvalBtn")
          }}</ElButton>
        </ElForm>
        <p v-if="runError" role="alert">{{ runError }}</p>
        <section
          v-if="result"
          :aria-label="t('ai.qualityPanel.resultSectionAria')"
          class="quality-result"
        >
          <h3>{{ result.name }}</h3>
          <ElDescriptions :column="isNarrow ? 1 : 3" border>
            <ElDescriptionsItem :label="t('ai.qualityPanel.hitRateLabel')">{{
              percent(result.report.hit_rate)
            }}</ElDescriptionsItem>
            <ElDescriptionsItem :label="t('ai.qualityPanel.recallLabel')">{{
              percent(result.report.recall)
            }}</ElDescriptionsItem>
            <ElDescriptionsItem :label="t('ai.qualityPanel.mrrLabel')">{{
              result.report.mrr.toFixed(3)
            }}</ElDescriptionsItem>
          </ElDescriptions>
          <p v-if="previous" class="quality-hint">
            {{
              t("ai.qualityPanel.comparePrevious", {
                hitDelta: delta(result.report.hit_rate, previous.report.hit_rate),
                recallDelta: delta(result.report.recall, previous.report.recall),
                mrrDelta: (result.report.mrr - previous.report.mrr).toFixed(3),
              })
            }}
          </p>
          <ElTable :data="result.report.cases">
            <ElTableColumn prop="query" :label="t('ai.qualityPanel.colQuery')" min-width="180" />
            <ElTableColumn :label="t('ai.qualityPanel.colExpectedDocs')" min-width="100"
              ><template #default="{ row }">{{
                row.expected_document_ids.join(", ")
              }}</template></ElTableColumn
            >
            <ElTableColumn :label="t('ai.qualityPanel.colRetrievedDocs')" min-width="160"
              ><template #default="{ row }">{{
                row.retrieved_document_ids.join(", ") || t("ai.qualityPanel.unretrieved")
              }}</template></ElTableColumn
            >
            <ElTableColumn :label="t('ai.qualityPanel.colRecall')" width="100"
              ><template #default="{ row }">{{ percent(row.recall) }}</template></ElTableColumn
            >
          </ElTable>
        </section>
        <div class="quality-toolbar">
          <h3>{{ t("ai.qualityPanel.historyHeading") }}</h3>
          <ElButton :loading="historyLoading" @click="loadHistory">{{
            t("ai.qualityPanel.refreshHistory")
          }}</ElButton>
        </div>
        <FaAsyncState
          v-if="historyError"
          state="error"
          :title="t('ai.qualityPanel.historyErrorTitle')"
          ><template #action
            ><ElButton @click="loadHistory">{{ t("ai.common.retry") }}</ElButton></template
          ></FaAsyncState
        >
        <ElTable v-else :data="history" :empty-text="t('ai.qualityPanel.historyEmpty')">
          <ElTableColumn prop="name" :label="t('ai.qualityPanel.colName')" min-width="150" />
          <ElTableColumn prop="retrieval_mode" :label="t('ai.qualityPanel.colMode')" width="110" />
          <ElTableColumn
            prop="created_time"
            :label="t('ai.qualityPanel.colTime')"
            min-width="165"
          />
          <!-- @vue-generic {Evaluation} -->
          <ElTableColumn :label="t('ai.common.actions')" width="150"
            ><template #default="{ row }"
              ><ElButton link @click="result = row">{{ t("ai.qualityPanel.viewResult") }}</ElButton
              ><ElButton link @click="reuse(row)">{{
                t("ai.qualityPanel.reuseDataset")
              }}</ElButton></template
            ></ElTableColumn
          >
        </ElTable>
        <ElPagination
          v-model:current-page="historyPage"
          :page-size="20"
          :total="historyTotal"
          layout="total, prev, pager, next"
          :pager-count="5"
          @current-change="loadHistory"
        />
      </ElTabPane>
      <ElTabPane v-if="isAdmin" :label="t('ai.qualityPanel.feedbackTab')" name="feedback">
        <div class="quality-toolbar">
          <ElSelect
            v-model="feedbackStatus"
            :aria-label="t('ai.qualityPanel.feedbackStatusAria')"
            @change="
              feedbackPage = 1;
              loadFeedback();
            "
            ><ElOption :label="t('ai.qualityPanel.statusPending')" value="pending" /><ElOption
              :label="t('ai.qualityPanel.statusResolved')"
              value="resolved" /></ElSelect
          ><ElButton :loading="feedbackLoading" @click="loadFeedback">{{
            t("ai.qualityPanel.refreshFeedback")
          }}</ElButton>
        </div>
        <FaAsyncState
          v-if="feedbackError"
          state="error"
          :title="t('ai.qualityPanel.feedbackErrorTitle')"
          ><template #action
            ><ElButton @click="loadFeedback">{{ t("ai.common.retry") }}</ElButton></template
          ></FaAsyncState
        >
        <ElTable v-else :data="feedback" :empty-text="t('ai.qualityPanel.feedbackEmpty')">
          <ElTableColumn
            prop="question"
            :label="t('ai.qualityPanel.colQuestion')"
            min-width="180"
            show-overflow-tooltip
          />
          <ElTableColumn :label="t('ai.qualityPanel.colRating')" width="100"
            ><template #default="{ row }">{{
              row.rating === "helpful"
                ? t("ai.qualityPanel.ratingHelpful")
                : t("ai.qualityPanel.ratingIncorrect")
            }}</template></ElTableColumn
          >
          <ElTableColumn
            prop="comment"
            :label="t('ai.qualityPanel.colComment')"
            min-width="200"
            show-overflow-tooltip
          />
          <!-- @vue-generic {AnswerFeedback} -->
          <ElTableColumn :label="t('ai.common.actions')" width="90"
            ><template #default="{ row }"
              ><ElButton
                link
                @click="
                  selectedFeedback = row;
                  resolution = row.resolution;
                "
                >{{ t("ai.qualityPanel.reviewBtn") }}</ElButton
              ></template
            ></ElTableColumn
          >
        </ElTable>
        <ElPagination
          v-model:current-page="feedbackPage"
          :page-size="20"
          :total="feedbackTotal"
          layout="total, prev, pager, next"
          :pager-count="5"
          @current-change="loadFeedback"
        />
      </ElTabPane>
    </ElTabs>
    <ElDialog
      :model-value="!!selectedFeedback"
      :title="t('ai.qualityPanel.reviewDialogTitle')"
      width="min(92vw, 680px)"
      append-to-body
      :close-on-click-modal="false"
      @update:model-value="selectedFeedback = undefined"
    >
      <template v-if="selectedFeedback">
        <h4>{{ t("ai.qualityPanel.originalQuestion") }}</h4>
        <p class="quality-text">{{ selectedFeedback.question }}</p>
        <h4>{{ t("ai.qualityPanel.originalAnswer") }}</h4>
        <p class="quality-text">{{ selectedFeedback.answer }}</p>
        <h4>{{ t("ai.qualityPanel.userFeedback") }}</h4>
        <p>
          {{
            selectedFeedback.rating === "helpful"
              ? t("ai.qualityPanel.ratingHelpful")
              : t("ai.qualityPanel.ratingIncorrect")
          }}
        </p>
        <p class="quality-text">{{ selectedFeedback.comment || t("ai.qualityPanel.noComment") }}</p>
        <label for="feedback-resolution">{{ t("ai.qualityPanel.resolutionLabel") }}</label
        ><ElInput
          id="feedback-resolution"
          v-model="resolution"
          type="textarea"
          :rows="3"
          maxlength="2000"
        />
        <p class="quality-hint">
          {{ t("ai.qualityPanel.resolutionHint") }}
        </p>
        <p v-if="reviewError" role="alert">{{ reviewError }}</p>
      </template>
      <template #footer
        ><ElButton :disabled="reviewing" @click="selectedFeedback = undefined">{{
          t("ai.common.close")
        }}</ElButton
        ><ElButton type="primary" :loading="reviewing" @click="review">{{
          t("ai.qualityPanel.markResolvedBtn")
        }}</ElButton></template
      >
    </ElDialog>
  </ElCard>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { useUserStore } from "@stores";
import type { KnowledgeBase } from "@/api/module_ai/knowledge";
import QualityAPI, {
  type AnswerFeedback,
  type Evaluation,
  type EvaluationCase,
} from "@/api/module_ai/quality";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { t } from "@/locales";

defineProps<{ bases: KnowledgeBase[] }>();
const isNarrow = useMediaQuery("(max-width: 640px)");
const userStore = useUserStore();
const isAdmin = computed(() => userStore.basicInfo?.is_superuser === true);
const tab = ref("evaluation");
const name = ref("");
const baseIds = ref<number[]>([]);
const topK = ref(5);
const datasetText = ref("");
const running = ref(false);
const runError = ref("");
const result = ref<Evaluation>();
const history = ref<Evaluation[]>([]);
const historyPage = ref(1);
const historyTotal = ref(0);
const historyLoading = ref(false);
const historyError = ref(false);
let historySequence = 0;
const previous = computed(() =>
  history.value.find(
    (item) => item.id < (result.value?.id || 0) && item.dataset_hash === result.value?.dataset_hash
  )
);
const feedback = ref<AnswerFeedback[]>([]);
const feedbackPage = ref(1);
const feedbackTotal = ref(0);
const feedbackStatus = ref("pending");
const feedbackLoading = ref(false);
const feedbackError = ref(false);
let feedbackSequence = 0;
const selectedFeedback = ref<AnswerFeedback>();
const resolution = ref("");
const reviewing = ref(false);
const reviewError = ref("");

const percent = (value: number) => `${(value * 100).toFixed(1)}%`;
const delta = (value: number, before: number) =>
  t("ai.qualityPanel.percentagePoints", {
    delta: `${value >= before ? "+" : ""}${((value - before) * 100).toFixed(1)}`,
  });

async function evaluate() {
  if (running.value) return;
  runError.value = "";
  let cases: EvaluationCase[];
  try {
    cases = JSON.parse(datasetText.value);
    if (
      !Array.isArray(cases) ||
      !cases.length ||
      cases.length > 20 ||
      cases.some(
        (item) =>
          !item ||
          typeof item.query !== "string" ||
          !item.query.trim() ||
          !Array.isArray(item.expected_document_ids) ||
          !item.expected_document_ids.length ||
          item.expected_document_ids.some((id) => !Number.isInteger(id) || id <= 0)
      )
    )
      throw new Error();
  } catch {
    runError.value = t("ai.qualityPanel.invalidDatasetError");
    return;
  }
  if (!name.value.trim() || !baseIds.value.length) {
    runError.value = t("ai.qualityPanel.missingNameOrKbError");
    return;
  }
  running.value = true;
  try {
    const response = await QualityAPI.evaluate({
      name: name.value.trim(),
      knowledge_base_ids: baseIds.value,
      top_k: topK.value,
      cases,
    });
    result.value = response.data.data;
    historyPage.value = 1;
    await loadHistory();
  } catch {
    runError.value = t("ai.qualityPanel.evalFailedError");
  } finally {
    running.value = false;
  }
}

function reuse(row: Evaluation) {
  name.value = row.name;
  baseIds.value = [...row.knowledge_base_ids];
  topK.value = row.top_k;
  datasetText.value = JSON.stringify(row.dataset, null, 2);
}

async function loadHistory() {
  const sequence = ++historySequence;
  historyLoading.value = true;
  historyError.value = false;
  const page = historyPage.value;
  try {
    const response = await QualityAPI.evaluations({ page_no: page });
    if (sequence === historySequence && page === historyPage.value) {
      history.value = response.data.data.items;
      historyTotal.value = response.data.data.total;
    }
  } catch {
    if (sequence === historySequence) historyError.value = true;
  } finally {
    if (sequence === historySequence) historyLoading.value = false;
  }
}

async function loadFeedback() {
  if (!isAdmin.value) return;
  const sequence = ++feedbackSequence;
  feedbackLoading.value = true;
  feedbackError.value = false;
  const selection = `${feedbackPage.value}:${feedbackStatus.value}`;
  try {
    const response = await QualityAPI.feedbackList({
      all_users: true,
      status: feedbackStatus.value,
      page_no: feedbackPage.value,
    });
    if (
      sequence === feedbackSequence &&
      selection === `${feedbackPage.value}:${feedbackStatus.value}`
    ) {
      feedback.value = response.data.data.items;
      feedbackTotal.value = response.data.data.total;
    }
  } catch {
    if (sequence === feedbackSequence) feedbackError.value = true;
  } finally {
    if (sequence === feedbackSequence) feedbackLoading.value = false;
  }
}

async function review() {
  if (!selectedFeedback.value || reviewing.value) return;
  reviewError.value = "";
  if (!resolution.value.trim()) {
    reviewError.value = t("ai.qualityPanel.missingResolutionError");
    return;
  }
  reviewing.value = true;
  try {
    await QualityAPI.review(selectedFeedback.value.id, {
      status: "resolved",
      resolution: resolution.value.trim(),
      expected_revision: selectedFeedback.value.revision,
    });
    selectedFeedback.value = undefined;
    await loadFeedback();
  } catch (error) {
    const status =
      typeof error === "object" && error !== null && "response" in error
        ? (error as { response?: { status?: number } }).response?.status
        : undefined;
    reviewError.value =
      status === 409 ? t("ai.qualityPanel.conflictError") : t("ai.qualityPanel.saveFeedbackError");
  } finally {
    reviewing.value = false;
  }
}
watch(tab, (value) => {
  if (value === "feedback") loadFeedback();
});
onMounted(loadHistory);
</script>

<style scoped>
.quality-panel {
  min-width: 0;
}

.quality-panel :deep(.el-select) {
  width: 100%;
}

.quality-hint {
  font-size: 12px;
  line-height: 1.7;
  color: var(--fa-color-text-muted);
}

.quality-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  margin: 24px 0 12px;
}

.quality-toolbar :deep(.el-select) {
  max-width: 180px;
}

.quality-result {
  margin-top: 24px;
}

.quality-text {
  max-height: 240px;
  overflow: auto;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.quality-panel :deep(.el-pagination) {
  flex-wrap: wrap;
  max-width: 100%;
  margin-top: 16px;
}

label {
  display: block;
  margin-bottom: 8px;
}
</style>
