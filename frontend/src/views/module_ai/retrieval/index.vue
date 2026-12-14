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
            maxlength="1000"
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
              <span v-if="Number.isFinite(item.distance)">{{
                t("ai.retrieval.metaDistance", { distance: Number(item.distance).toFixed(4) })
              }}</span>
              <span v-if="Number.isFinite(item.score)"
                >{{
                  retrievalMode === "bm25"
                    ? t("ai.retrieval.scoreBm25")
                    : t("ai.retrieval.scoreHybrid")
                }}
                {{ Number(item.score).toFixed(4) }}</span
              >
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
import KnowledgeAPI, { type KnowledgeBase, type RetrievalHit } from "@/api/module_ai/knowledge";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import QualityPanel from "./QualityPanel.vue";
import { t } from "@/locales";

defineOptions({ name: "AiRetrievalTest" });

const route = useRoute();
const qualityVisible = ref(false);
const bases = ref<KnowledgeBase[]>([]);
const basesError = ref(false);
const isNarrowViewport = useMediaQuery("(max-width: 640px)");
const results = ref<RetrievalHit[]>([]);
const retrievalMode = ref<"vector" | "bm25" | "hybrid">("vector");
const showAdvanced = ref(false);
const asyncState = ref<"idle" | "loading" | "empty" | "error" | "done">("idle");

const asyncStateForDisplay = computed(() => {
  const state = asyncState.value;
  if (state === "loading" || state === "empty" || state === "error") {
    return state;
  }
  return null;
});

const form = reactive({
  query: "",
  knowledge_base_ids: [] as number[],
  top_k: 5,
});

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
    const res = await KnowledgeAPI.testRetrieval({ ...form });
    results.value = res.data?.data?.results || [];
    retrievalMode.value = res.data?.data?.retrieval_mode || "vector";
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
