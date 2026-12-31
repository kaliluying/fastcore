<template>
  <div class="retrieval-page">
    <FaAiPageHeader :title="t('ai.retrieval.title')" :description="t('ai.retrieval.description')">
      <template #actions
        ><ElButton @click="qualityVisible = !qualityVisible">{{
          qualityVisible ? t("ai.retrieval.backToSingle") : t("ai.retrieval.batchEvalAndFeedback")
        }}</ElButton></template
      >
    </FaAiPageHeader>
    <QualityPanel v-if="qualityVisible" :bases="bases" />
    <ElCard v-show="!qualityVisible" shadow="never" class="retrieval-card">
      <FaAsyncState
        v-if="basesError"
        state="error"
        :title="t('ai.retrieval.loadBasesErrorTitle')"
        :description="t('ai.retrieval.loadBasesErrorDesc')"
      >
        <template #action
          ><ElButton @click="loadBases">{{ t("ai.retrieval.retryLoad") }}</ElButton></template
        >
      </FaAsyncState>
      <!-- 主查询区 -->
      <ElForm
        :model="form"
        label-width="80px"
        class="retrieval-form"
        :label-position="isNarrowViewport ? 'top' : 'right'"
      >
        <ElFormItem :label="t('ai.retrieval.kbLabel')">
          <ElSelect
            v-model="form.knowledge_base_ids"
            multiple
            filterable
            clearable
            class="base-select"
            :placeholder="t('ai.retrieval.kbPlaceholder')"
          >
            <ElOption
              v-for="item in bases"
              :key="item.id"
              :label="item.name"
              :value="item.id || 0"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('ai.retrieval.queryLabel')">
          <ElInput
            v-model="form.query"
            type="textarea"
            :placeholder="t('ai.retrieval.queryPlaceholder')"
            :rows="4"
            maxlength="8000"
            show-word-limit
          />
        </ElFormItem>

        <!-- 高级设置 -->
        <ElFormItem>
          <ElButton
            link
            type="primary"
            class="advanced-toggle"
            :aria-expanded="showAdvanced"
            @click="showAdvanced = !showAdvanced"
          >
            {{ t("ai.retrieval.advancedSettings") }}
            <span class="toggle-icon">{{ showAdvanced ? "▲" : "▼" }}</span>
          </ElButton>
        </ElFormItem>
        <div v-show="showAdvanced" class="advanced-panel">
          <ElFormItem :label="t('ai.retrieval.topKLabel')">
            <ElInputNumber v-model="form.top_k" :min="1" :max="20" />
          </ElFormItem>
          <ElFormItem :label="t('ai.retrieval.modeLabel')">
            <ElSelect
              v-model="form.retrieval_mode"
              clearable
              class="mode-select"
              :placeholder="t('ai.retrieval.modeDefault')"
            >
              <ElOption :label="t('ai.retrieval.modeHybrid')" value="hybrid" />
              <ElOption :label="t('ai.retrieval.modeVector')" value="vector" />
              <ElOption :label="t('ai.retrieval.modeBm25')" value="bm25" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem
            v-if="!form.retrieval_mode || form.retrieval_mode === 'hybrid'"
            :label="t('ai.retrieval.alphaLabel')"
          >
            <ElInputNumber
              v-model="form.alpha"
              :min="0"
              :max="1"
              :step="0.1"
              :precision="2"
              :value-on-clear="null"
              :placeholder="t('ai.retrieval.alphaPlaceholder')"
            />
          </ElFormItem>
          <ElFormItem :label="t('ai.retrieval.thresholdLabel')">
            <div class="threshold-field">
              <ElInputNumber
                v-model="form.score_threshold"
                :min="0"
                :step="0.01"
                :precision="4"
                :value-on-clear="null"
                :placeholder="t('ai.retrieval.thresholdPlaceholder')"
              />
              <span class="threshold-hint">{{ thresholdScaleHint }}</span>
              <span v-if="showRerankThresholdHint" class="threshold-hint">{{
                t("ai.retrieval.thresholdHintRerankOverride")
              }}</span>
            </div>
          </ElFormItem>
          <ElFormItem :label="t('ai.retrieval.rerankLabel')">
            <ElSelect
              v-model="form.use_rerank"
              clearable
              class="mode-select"
              :placeholder="t('ai.retrieval.rerankDefault')"
            >
              <ElOption :label="t('ai.retrieval.rerankOn')" :value="true" />
              <ElOption :label="t('ai.retrieval.rerankOff')" :value="false" />
            </ElSelect>
          </ElFormItem>
        </div>

        <ElFormItem>
          <ElButton
            type="primary"
            :icon="Search"
            :loading="asyncState === 'loading'"
            @click="testRetrieval"
            >{{ t("ai.retrieval.searchBtn") }}</ElButton
          >
        </ElFormItem>
      </ElForm>

      <ElDivider />

      <!-- 检索结果 -->
      <div class="results-section">
        <p class="results-title">{{ t("ai.retrieval.resultsTitle") }}</p>

        <ElAlert
          v-if="diagnostics && diagnostics.degraded_backends.length > 0"
          type="warning"
          show-icon
          :closable="false"
          class="degraded-alert"
          :title="
            t('ai.retrieval.degradedWarning', {
              backends: diagnostics.degraded_backends.join(', '),
            })
          "
        />

        <div v-if="diagnostics" class="diag-bar fa-data fa-num">
          <span>{{ t("ai.retrieval.diagMode", { mode: diagnostics.retrieval_mode }) }}</span>
          <span v-if="diagnostics.alpha_used != null">{{
            t("ai.retrieval.diagAlpha", { alpha: diagnostics.alpha_used.toFixed(2) })
          }}</span>
          <span v-if="diagnostics.query_type">{{
            t("ai.retrieval.diagQueryType", { type: diagnostics.query_type })
          }}</span>
          <span v-if="diagnostics.elapsed_ms != null">{{
            t("ai.retrieval.diagElapsed", { ms: diagnostics.elapsed_ms.toFixed(2) })
          }}</span>
          <span v-if="(diagnostics.filtered_count ?? 0) > 0">{{
            t("ai.retrieval.diagFiltered", { count: diagnostics.filtered_count ?? 0 })
          }}</span>
          <span v-if="(diagnostics.deduplicated_count ?? 0) > 0">{{
            t("ai.retrieval.diagDeduplicated", { count: diagnostics.deduplicated_count ?? 0 })
          }}</span>
          <span v-if="diagnostics.rerank_applied != null">{{
            diagnostics.rerank_applied
              ? diagnostics.rerank_elapsed_ms != null
                ? t("ai.retrieval.diagRerankAppliedMs", {
                    ms: diagnostics.rerank_elapsed_ms.toFixed(2),
                  })
                : t("ai.retrieval.diagRerankApplied")
              : t("ai.retrieval.diagRerankOff")
          }}</span>
        </div>

        <FaAsyncState
          v-if="asyncState === 'idle'"
          state="empty"
          :title="t('ai.retrieval.idleTitle')"
          :description="t('ai.retrieval.idleDesc')"
        />

        <FaAsyncState
          v-else-if="asyncStateForDisplay"
          :state="asyncStateForDisplay"
          :title="
            asyncState === 'error'
              ? t('ai.retrieval.errorTitle')
              : asyncState === 'empty'
                ? t('ai.retrieval.emptyTitle')
                : undefined
          "
          :description="
            asyncState === 'error'
              ? t('ai.retrieval.errorDesc')
              : asyncState === 'empty'
                ? t('ai.retrieval.emptyDesc')
                : undefined
          "
        >
          <template v-if="asyncState === 'error'" #action
            ><ElButton @click="testRetrieval">{{
              t("ai.retrieval.retrySearch")
            }}</ElButton></template
          >
        </FaAsyncState>

        <div v-else-if="asyncState === 'done'" class="result-list">
          <article v-for="(item, index) in results" :key="index" class="result-card">
            <div class="result-meta fa-data fa-num">
              <span class="result-number">#{{ index + 1 }}</span>
              <span v-if="item.metadata.knowledge_base_id != null">{{
                t("ai.retrieval.metaKb", { id: String(item.metadata.knowledge_base_id) })
              }}</span>
              <span v-if="item.metadata.document_id != null">{{
                t("ai.retrieval.metaDoc", { id: String(item.metadata.document_id) })
              }}</span>
              <span v-if="item.metadata.chunk_index != null">{{
                t("ai.retrieval.metaChunk", { index: String(item.metadata.chunk_index) })
              }}</span>
              <span v-if="Number.isFinite(item.rerank_score)"
                >{{ t("ai.retrieval.scoreRerank") }}
                {{ Number(item.rerank_score).toFixed(4) }}</span
              >
              <span v-if="Number.isFinite(item.rrf_score)"
                >{{ t("ai.retrieval.scoreRrf") }} {{ Number(item.rrf_score).toFixed(4) }}</span
              >
              <span v-else-if="Number.isFinite(item.score)"
                >{{
                  retrievalMode === "bm25"
                    ? t("ai.retrieval.scoreBm25")
                    : retrievalMode === "vector"
                      ? t("ai.retrieval.scoreVector")
                      : t("ai.retrieval.scoreHybrid")
                }}
                {{ Number(item.score).toFixed(4) }}</span
              >
              <span v-if="retrievalMode === 'hybrid' && Number.isFinite(item.bm25_score)"
                >{{ t("ai.retrieval.scoreBm25") }} {{ Number(item.bm25_score).toFixed(4) }}</span
              >
              <span v-if="Number.isFinite(item.vector_score) && retrievalMode === 'hybrid'"
                >{{ t("ai.retrieval.scoreVector") }}
                {{ Number(item.vector_score).toFixed(4) }}</span
              >
              <span v-if="Number.isFinite(item.distance)">{{
                t("ai.retrieval.metaDistance", { distance: Number(item.distance).toFixed(4) })
              }}</span>
              <span v-if="item.vector_rank != null">{{
                t("ai.retrieval.metaVectorRank", { rank: item.vector_rank })
              }}</span>
              <span v-if="item.bm25_rank != null">{{
                t("ai.retrieval.metaBm25Rank", { rank: item.bm25_rank })
              }}</span>
            </div>
            <p class="result-content">{{ item.content }}</p>
          </article>
        </div>
      </div>
    </ElCard>
  </div>
</template>

<script setup lang="ts">
import { computed, onActivated, onMounted, reactive, ref } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { ElMessage } from "element-plus";
import { Search } from "@element-plus/icons-vue";
import { useRoute } from "vue-router";
import KnowledgeAPI, {
  type KnowledgeBase,
  type RetrievalHit,
  type RetrievalTestForm,
} from "@/api/module_ai/knowledge";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import QualityPanel from "./QualityPanel.vue";
import { t } from "@/locales";

defineOptions({ name: "AiRetrievalTest" });

interface RetrievalDiagSummary {
  retrieval_mode: "vector" | "bm25" | "hybrid";
  alpha_used?: number;
  query_type?: string | null;
  elapsed_ms?: number;
  degraded_backends: string[];
  filtered_count?: number;
  deduplicated_count?: number;
  rerank_applied?: boolean;
  rerank_elapsed_ms?: number | null;
  rerank_model?: string | null;
}

const route = useRoute();
const qualityVisible = ref(false);
const bases = ref<KnowledgeBase[]>([]);
const basesError = ref(false);
const isNarrowViewport = useMediaQuery("(max-width: 640px)");
const results = ref<RetrievalHit[]>([]);
const retrievalMode = ref<"vector" | "bm25" | "hybrid">("vector");
const diagnostics = ref<RetrievalDiagSummary | null>(null);
const showAdvanced = ref(false);
const asyncState = ref<"idle" | "loading" | "empty" | "error" | "done">("idle");

const asyncStateForDisplay = computed(() => {
  const state = asyncState.value;
  if (state === "loading" || state === "empty" || state === "error") {
    return state;
  }
  return null;
});

const form = reactive<{
  query: string;
  knowledge_base_ids: number[];
  top_k: number;
  retrieval_mode?: "vector" | "bm25" | "hybrid";
  alpha?: number;
  score_threshold?: number;
  use_rerank?: boolean;
}>({
  query: "",
  knowledge_base_ids: [],
  top_k: 5,
  retrieval_mode: undefined,
  alpha: undefined,
  score_threshold: undefined,
  use_rerank: undefined,
});

const thresholdScaleHint = computed(() => {
  if (form.retrieval_mode === "vector") {
    return t("ai.retrieval.thresholdHintVector");
  }
  if (form.retrieval_mode === "bm25") {
    return t("ai.retrieval.thresholdHintBm25");
  }
  return t("ai.retrieval.thresholdHintHybrid");
});

const showRerankThresholdHint = computed(
  () =>
    (form.use_rerank === true || Boolean(diagnostics.value?.rerank_applied)) &&
    form.score_threshold != null &&
    Number.isFinite(form.score_threshold)
);

const loadBases = async () => {
  basesError.value = false;
  try {
    const res = await KnowledgeAPI.optionselect();
    bases.value = (res.data?.data || []).filter((item) => item.id != null);
  } catch {
    basesError.value = true;
  }
};

const testRetrieval = async () => {
  if (!form.query.trim()) {
    ElMessage.warning(t("ai.retrieval.queryRequiredWarning"));
    return;
  }
  if (!form.knowledge_base_ids.length) {
    ElMessage.warning(t("ai.retrieval.kbRequiredWarning"));
    return;
  }
  asyncState.value = "loading";
  try {
    const payload: RetrievalTestForm = {
      query: form.query,
      knowledge_base_ids: form.knowledge_base_ids,
      top_k: form.top_k,
    };
    if (form.retrieval_mode) {
      payload.retrieval_mode = form.retrieval_mode;
    }
    if (
      (!form.retrieval_mode || form.retrieval_mode === "hybrid") &&
      form.alpha != null &&
      Number.isFinite(form.alpha)
    ) {
      payload.alpha = form.alpha;
    }
    if (form.score_threshold != null && Number.isFinite(form.score_threshold)) {
      payload.score_threshold = form.score_threshold;
    }
    if (typeof form.use_rerank === "boolean") {
      payload.use_rerank = form.use_rerank;
    }
    const res = await KnowledgeAPI.testRetrieval(payload);
    const data = res.data?.data;
    results.value = data?.results || [];
    retrievalMode.value = data?.retrieval_mode || "vector";
    diagnostics.value = data
      ? {
          retrieval_mode: retrievalMode.value,
          alpha_used: data.alpha_used,
          query_type: data.query_type,
          elapsed_ms: data.elapsed_ms,
          degraded_backends: data.degraded_backends || [],
          filtered_count: data.filtered_count,
          deduplicated_count: data.deduplicated_count,
          rerank_applied: data.rerank_applied,
          rerank_elapsed_ms: data.rerank_elapsed_ms,
          rerank_model: data.rerank_model,
        }
      : null;
    asyncState.value = results.value.length ? "done" : "empty";
  } catch {
    asyncState.value = "error";
  }
};

const applyRouteQuery = () => {
  const knowledgeBaseId = Number(route.query.knowledge_base_id);
  if (Number.isFinite(knowledgeBaseId) && knowledgeBaseId > 0) {
    form.knowledge_base_ids = [knowledgeBaseId];
  }
};

onMounted(async () => {
  await loadBases();
  applyRouteQuery();
});

// KeepAlive 缓存后 onMounted 不再触发，激活时重新应用路由 query。
onActivated(applyRouteQuery);
</script>

<style scoped>
.retrieval-card {
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-panel);
}

.retrieval-card :deep(.el-card__body) {
  padding: 24px;
}

.retrieval-form {
  max-width: 920px;
}

.base-select {
  width: min(360px, 100%);
}

.mode-select {
  width: min(240px, 100%);
}

.threshold-field {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.threshold-hint {
  font-size: var(--fa-text-caption);
  line-height: 1.4;
  color: var(--fa-color-text-muted);
}

.degraded-alert {
  margin-bottom: 12px;
}

.diag-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  font-size: var(--fa-text-caption);
  color: var(--fa-color-text-muted);
}

.diag-bar span {
  padding: 2px 8px;
  background: var(--fa-color-canvas);
  border: 1px solid var(--fa-color-border);
  border-radius: 4px;
}

.advanced-toggle {
  padding: 0;
  font-size: var(--fa-text-body);
}

.toggle-icon {
  margin-left: 4px;
  font-size: 10px;
}

.advanced-panel {
  padding-left: 8px;
  margin-bottom: 8px;
  border-left: 2px solid var(--el-border-color-light);
}

.results-title {
  margin: 0 0 12px;
  font-size: var(--fa-text-section);
  font-weight: 650;
  color: var(--el-text-color-primary);
}

.result-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-card {
  padding: 8px 0 8px 8px;
  border-left: 2px solid var(--fa-color-accent-soft);
}

.result-number {
  color: var(--fa-color-text);
}

.result-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
  color: var(--el-text-color-secondary);
}

.result-content {
  margin: 0;
  font-size: var(--fa-text-body);
  line-height: var(--fa-leading-normal);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

@media (width <= 800px) {
  .retrieval-card :deep(.el-card__body) {
    padding: 16px;
  }

  .base-select {
    width: 100%;
  }
}
</style>
