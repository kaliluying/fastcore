<template>
  <div class="document-page">
    <FaAiPageHeader :title="t('ai.document.title')" :description="t('ai.document.description')">
      <template #actions>
        <ElButton
          v-if="hasAuth('module_ai:document:create')"
          type="primary"
          :icon="Upload"
          @click="openUploadDialog"
          >{{ t("ai.document.uploadBtn") }}</ElButton
        >
      </template>
    </FaAiPageHeader>
    <ElCard shadow="never" class="document-card">
      <div class="toolbar">
        <ElForm :inline="true" :model="query">
          <ElFormItem :label="t('ai.document.kbLabel')">
            <ElSelect v-model="query.knowledge_base_id" clearable filterable class="base-select">
              <ElOption
                v-for="item in bases"
                :key="item.id"
                :label="item.name"
                :value="item.id || 0"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem :label="t('ai.document.fileNameLabel')">
            <ElInput
              v-model="query.file_name"
              clearable
              :placeholder="t('ai.document.fileNamePlaceholder')"
              @keyup.enter="loadData()"
            />
          </ElFormItem>
          <ElFormItem>
            <ElButton type="primary" :icon="Search" @click="loadData()">{{
              t("ai.common.query")
            }}</ElButton>
            <ElButton :icon="Refresh" @click="resetQuery">{{ t("ai.common.reset") }}</ElButton>
          </ElFormItem>
        </ElForm>
      </div>

      <FaAsyncState
        v-if="loadError || pollingPaused"
        :state="loadError ? 'error' : 'partial'"
        :title="loadError ? t('ai.document.loadErrorTitle') : t('ai.document.pollingPausedTitle')"
        :description="
          loadError ? t('ai.document.loadErrorDesc') : t('ai.document.pollingPausedDesc')
        "
      >
        <template #action
          ><ElButton :loading="loading" @click="loadData()">{{
            t("ai.document.refreshStatus")
          }}</ElButton></template
        >
      </FaAsyncState>
      <p v-else-if="hasProcessingDocuments" class="processing-hint" role="status">
        {{ t("ai.document.processingHint") }}
      </p>
      <FaAsyncState
        v-if="loading || (!rows.length && !loadError)"
        :state="loading ? 'loading' : 'empty'"
        :title="loading ? undefined : t('ai.document.emptyTitle')"
        :description="t('ai.document.emptyDesc')"
      />
      <p v-if="!loading && rows.length && isNarrowViewport" class="table-scroll-hint">
        {{ t("ai.common.scrollHint") }}
      </p>
      <ElTable v-if="!loading && rows.length" :data="rows" row-key="id">
        <ElTableColumn prop="id" :label="t('ai.document.colId')" width="84" class-name="fa-num">
          <template #default="{ row }">{{ row.id ?? "-" }}</template>
        </ElTableColumn>
        <ElTableColumn
          prop="file_name"
          :label="t('ai.document.colFileName')"
          min-width="180"
          show-overflow-tooltip
        />
        <ElTableColumn prop="file_type" :label="t('ai.document.colType')" width="64" />
        <ElTableColumn prop="file_size" :label="t('ai.document.colSize')" width="86">
          <template #default="{ row }">{{ formatSize(row.file_size) }}</template>
        </ElTableColumn>
        <ElTableColumn :label="t('ai.document.colNote')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.error_message" role="status">{{ row.error_message }}</span>
            <span v-else>{{
              row.index_status === "success"
                ? t("ai.document.noteReady")
                : t("ai.document.notePending")
            }}</span>
          </template>
        </ElTableColumn>
        <!-- @vue-generic {KnowledgeDocument} -->
        <ElTableColumn :label="t('ai.document.colStatus')" width="94">
          <template #default="{ row }">
            <ElTooltip v-if="row.error_message" :content="row.error_message" placement="top">
              <ElTag :type="documentStatusMeta(row).type" size="small">{{
                documentStatusMeta(row).label
              }}</ElTag>
            </ElTooltip>
            <ElTag v-else :type="documentStatusMeta(row).type" size="small">{{
              documentStatusMeta(row).label
            }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="chunk_count" :label="t('ai.document.colChunkCount')" width="72" />
        <ElTableColumn
          prop="created_time"
          :label="t('ai.document.colCreatedTime')"
          width="160"
          show-overflow-tooltip
        />
        <!-- @vue-generic {KnowledgeDocument} -->
        <ElTableColumn
          :label="t('ai.common.actions')"
          width="210"
          :fixed="isNarrowViewport ? false : 'right'"
        >
          <template #default="{ row }">
            <ElButton link type="primary" @click="selectedDocument = row">{{
              t("ai.document.viewContent")
            }}</ElButton>
            <ElButton
              v-if="hasAuth('module_ai:document:create')"
              link
              type="primary"
              :loading="reindexingIds.has(row.id || 0)"
              :disabled="
                row.index_status === 'indexing' ||
                row.parse_status === 'parsing' ||
                (isProcessing(row) && !pollingPaused)
              "
              @click="reindex(row)"
              >{{ t("ai.document.reindex") }}</ElButton
            >
            <ElButton
              v-if="hasAuth('module_ai:document:delete')"
              link
              type="danger"
              :disabled="
                row.index_status === 'indexing' ||
                row.parse_status === 'parsing' ||
                reindexingIds.has(row.id || 0)
              "
              @click="remove(row)"
              >{{ t("ai.common.delete") }}</ElButton
            >
          </template>
        </ElTableColumn>
      </ElTable>

      <ElPagination
        v-model:current-page="query.page_no"
        v-model:page-size="query.page_size"
        class="pagination"
        :layout="isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'"
        :pager-count="isNarrowViewport ? 5 : 7"
        :total="total"
        @size-change="loadData()"
        @current-change="loadData()"
      />
    </ElCard>

    <DocumentInspector
      :document="selectedDocument"
      :highlight-chunk-index="highlightTarget?.chunkIndex ?? null"
      :highlight-chunk-id="highlightTarget?.chunkId ?? null"
      @close="closeInspector"
      @changed="loadData()"
    />

    <ElDialog
      v-model="uploadDialogVisible"
      :title="t('ai.document.uploadDialogTitle')"
      width="min(92vw, 520px)"
    >
      <ElForm label-width="90px" :label-position="isNarrowViewport ? 'top' : 'right'">
        <ElFormItem :label="t('ai.document.kbLabel')" required>
          <ElSelect
            v-model="uploadForm.knowledge_base_id"
            class="upload-base-select"
            filterable
            :placeholder="t('ai.document.selectKbPlaceholder')"
          >
            <ElOption
              v-for="item in bases"
              :key="item.id"
              :label="item.name"
              :value="item.id || 0"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('ai.document.documentFieldLabel')" required>
          <ElUpload
            drag
            :http-request="uploadFile"
            :show-file-list="false"
            :disabled="!uploadForm.knowledge_base_id || uploading"
            :accept="DOCUMENT_ACCEPT"
            :before-upload="beforeUpload"
          >
            <ElIcon class="el-icon--upload"><Upload /></ElIcon>
            <div class="el-upload__text">
              {{ uploading ? t("ai.document.uploadingText") : t("ai.document.uploadDragText") }}
            </div>
            <template #tip>
              <div class="el-upload__tip">
                {{ t("ai.document.uploadTip", { formats: DOCUMENT_FORMAT_LABEL }) }}
              </div>
            </template>
          </ElUpload>
        </ElFormItem>
      </ElForm>
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import { onActivated, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox, type UploadRequestOptions } from "element-plus";
import { Refresh, Search, Upload } from "@element-plus/icons-vue";
import { useRoute } from "vue-router";
import { useMediaQuery } from "@vueuse/core";
import KnowledgeAPI, {
  type KnowledgeBase,
  type KnowledgeDocument,
} from "@/api/module_ai/knowledge";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";

import DocumentInspector from "./DocumentInspector.vue";
import { DOCUMENT_ACCEPT, DOCUMENT_FORMAT_LABEL, isSupportedDocument } from "../documentFormats";
import { useIndexingList } from "../useIndexingList";
import { useAuth } from "@/hooks/core/useAuth";
import { t } from "@/locales";

defineOptions({ name: "AiKnowledgeDocument" });

const route = useRoute();
const { hasAuth } = useAuth();
const selectedDocument = ref<KnowledgeDocument | null>(null);
const highlightTarget = ref<{ chunkIndex: number | null; chunkId: string | null } | null>(null);
const isNarrowViewport = useMediaQuery("(max-width: 800px)");
const uploading = ref(false);
const reindexingIds = ref(new Set<number>());
const isProcessing = (row: KnowledgeDocument) =>
  row.index_status !== "success" && row.index_status !== "failed";
const bases = ref<KnowledgeBase[]>([]);
const uploadDialogVisible = ref(false);

const query = reactive({
  page_no: 1,
  page_size: 10,
  knowledge_base_id: undefined as number | undefined,
  file_name: "",
});

const uploadForm = reactive({
  knowledge_base_id: undefined as number | undefined,
});

const openUploadDialog = () => {
  uploadForm.knowledge_base_id =
    query.knowledge_base_id || (bases.value.length === 1 ? bases.value[0]?.id : undefined);
  uploadDialogVisible.value = true;
};

const closeInspector = () => {
  selectedDocument.value = null;
  highlightTarget.value = null;
  consumedJumpKey = "";
  appliedRouteQuery = "";
};

const parsePositiveInt = (raw: unknown): number | undefined => {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string" && typeof value !== "number") return undefined;
  const trimmed = String(value).trim();
  if (!/^\d+$/.test(trimmed)) return undefined;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : undefined;
};

const parseNonNegativeInt = (raw: unknown): number | null => {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string" && typeof value !== "number") return null;
  const trimmed = String(value).trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : null;
};

const parseQueryString = (raw: unknown): string | null => {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed || null;
};

interface DocumentJumpRequest {
  knowledgeBaseId?: number;
  documentId?: number;
  chunkIndex: number | null;
  chunkId: string | null;
  key: string;
}

const parseJumpRequest = (): DocumentJumpRequest => {
  const knowledgeBaseId =
    parsePositiveInt(route.query.knowledgeBaseId) ??
    parsePositiveInt(route.query.knowledge_base_id);
  const documentId = parsePositiveInt(route.query.documentId);
  const chunkIndex = parseNonNegativeInt(route.query.chunkIndex);
  const chunkId = parseQueryString(route.query.chunkId);
  const key = [knowledgeBaseId ?? "", documentId ?? "", chunkIndex ?? "", chunkId ?? ""].join("|");
  return { knowledgeBaseId, documentId, chunkIndex, chunkId, key };
};

let appliedRouteQuery = "";
let consumedJumpKey = "";
let jumpSequence = 0;
let basesLoaded = false;

// 返回 false 表示路由 query 没变（如从其它标签切回），避免重复触发上传框等深链动作。
const applyRouteQuery = (): boolean => {
  if (route.fullPath === appliedRouteQuery) return false;
  appliedRouteQuery = route.fullPath;
  const jump = parseJumpRequest();
  if (jump.knowledgeBaseId !== undefined) {
    query.knowledge_base_id = jump.knowledgeBaseId;
    uploadForm.knowledge_base_id = jump.knowledgeBaseId;
  }
  return true;
};

const findTargetDocument = async (
  documentId: number,
  knowledgeBaseId?: number
): Promise<KnowledgeDocument | null> => {
  const localMatch = rows.value.find((item) => item.id === documentId);
  if (localMatch) return localMatch;
  try {
    const firstPage = await KnowledgeAPI.listDocument({
      page_no: 1,
      page_size: 100,
      knowledge_base_id: knowledgeBaseId,
    });
    const pageData = firstPage.data?.data;
    const match = pageData?.items?.find((item) => item.id === documentId);
    if (match) return match;
    // 最多扫描 5 页（共 500 条文档），避免超大知识库下产生过量翻页请求；如需更大范围可改为后端按 ID 查询接口。
    const totalCount = pageData?.total ?? 0;
    const maxPages = Math.min(Math.ceil(totalCount / 100), 5);
    for (let pageNo = 2; pageNo <= maxPages; pageNo++) {
      const nextResp = await KnowledgeAPI.listDocument({
        page_no: pageNo,
        page_size: 100,
        knowledge_base_id: knowledgeBaseId,
      });
      const nextMatch = nextResp.data?.data?.items?.find((item) => item.id === documentId);
      if (nextMatch) return nextMatch;
    }
    return null;
  } catch {
    return null;
  }
};

const consumeJumpQuery = async () => {
  const jump = parseJumpRequest();
  if (jump.documentId === undefined) return;
  if (jump.key === consumedJumpKey) return;
  consumedJumpKey = jump.key;
  const currentJump = ++jumpSequence;

  // 若携带 knowledgeBaseId 且当前用户可见知识库列表已加载，但无权访问该库，直接拦截提示，不回退到其他库检索。
  if (
    jump.knowledgeBaseId !== undefined &&
    basesLoaded &&
    !bases.value.some((item) => item.id === jump.knowledgeBaseId)
  ) {
    ElMessage.warning(t("ai.document.jumpDocumentNotFound"));
    return;
  }

  if (jump.knowledgeBaseId !== undefined) {
    query.knowledge_base_id = jump.knowledgeBaseId;
    uploadForm.knowledge_base_id = jump.knowledgeBaseId;
  }

  const targetDoc = await findTargetDocument(jump.documentId, jump.knowledgeBaseId);
  if (!isActive() || currentJump !== jumpSequence) return;
  if (!targetDoc) {
    ElMessage.warning(t("ai.document.jumpDocumentNotFound"));
    return;
  }
  highlightTarget.value = {
    chunkIndex: jump.chunkIndex,
    chunkId: jump.chunkId,
  };
  selectedDocument.value = targetDoc;
};

// 页面被 KeepAlive 缓存后 onMounted 不再触发，需在激活时重新应用路由 query；
// 必须注册在 useIndexingList 之前，否则其 onActivated 会先用旧 query 刷新。
onActivated(() => {
  if (!applyRouteQuery()) return;
  if (route.query.upload === "1") openUploadDialog();
  void consumeJumpQuery();
});

watch(
  () => route.fullPath,
  () => {
    if (!basesLoaded) return;
    if (!applyRouteQuery()) return;
    if (route.query.upload === "1") openUploadDialog();
    void loadData().then(() => consumeJumpQuery());
  }
);

const loadBases = async () => {
  const res = await KnowledgeAPI.optionselect();
  bases.value = (res.data?.data || []).filter((item) => item.id != null);
};

const {
  rows,
  total,
  loading,
  loadError,
  pollingPaused,
  hasProcessing: hasProcessingDocuments,
  loadData,
  isActive,
} = useIndexingList(
  async () => (await KnowledgeAPI.listDocument({ ...query })).data?.data,
  isProcessing
);

const resetQuery = () => {
  query.page_no = 1;
  query.knowledge_base_id = undefined;
  query.file_name = "";
  loadData();
};

// 与后端 MAX_FILE_SIZE（setting.py，10MB）保持一致，否则 11-50MB 文件会先通过前端再被服务端拒绝。
const MAX_UPLOAD_MB = 10;

const beforeUpload = (file: File): boolean => {
  if (!isSupportedDocument(file.name)) {
    ElMessage.error(t("ai.document.unsupportedFormat", { formats: DOCUMENT_FORMAT_LABEL }));
    return false;
  }
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
    ElMessage.error(t("ai.document.fileTooLarge", { maxMb: MAX_UPLOAD_MB }));
    return false;
  }
  return true;
};

const uploadFile = async (options: UploadRequestOptions) => {
  if (uploading.value) return;
  if (!uploadForm.knowledge_base_id) {
    ElMessage.warning(t("ai.document.selectKbWarning"));
    return;
  }
  const form = new FormData();
  form.append("knowledge_base_id", String(uploadForm.knowledge_base_id));
  form.append("file", options.file);
  uploading.value = true;
  try {
    await KnowledgeAPI.uploadDocument(form);
    ElMessage.success(t("ai.document.uploadAccepted"));
    uploadDialogVisible.value = false;
    await loadData();
  } finally {
    uploading.value = false;
  }
};

const reindex = async (row: KnowledgeDocument) => {
  if (
    !row.id ||
    reindexingIds.value.has(row.id) ||
    row.index_status === "indexing" ||
    row.parse_status === "parsing"
  )
    return;
  reindexingIds.value.add(row.id);
  try {
    const res = await KnowledgeAPI.reindexDocument(row.id);
    const document = res.data?.data as KnowledgeDocument | undefined;
    if (document?.index_status === "success") {
      ElMessage.success(t("ai.document.reindexSuccess"));
    } else {
      ElMessage.warning(t("ai.document.reindexPending"));
    }
  } catch {
    // 错误提示已由全局响应拦截器处理；保持列表已加载态，避免把列表置为“加载失败”。
  } finally {
    reindexingIds.value.delete(row.id);
    await loadData();
  }
};

const remove = async (row: KnowledgeDocument) => {
  if (!row.id) return;
  try {
    await ElMessageBox.confirm(
      t("ai.document.deleteConfirmMessage", { name: row.file_name }),
      t("ai.common.deleteConfirmTitle"),
      { type: "warning" }
    );
    await KnowledgeAPI.deleteDocument([row.id]);
    ElMessage.success(t("ai.common.deleteSuccess"));
    await loadData();
  } catch (error: unknown) {
    if (error === "cancel" || error === "close") return;
  }
};

const formatSize = (size: number) => {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
};

const documentStatusMeta = (row: KnowledgeDocument) => {
  if (row.parse_status === "failed")
    return { label: t("ai.document.statusParseFailed"), type: "danger" as const };
  if (row.index_status === "failed")
    return { label: t("ai.document.statusIndexFailed"), type: "danger" as const };
  if (row.index_status === "success")
    return { label: t("ai.document.statusReady"), type: "success" as const };
  if (row.parse_status === "parsing")
    return { label: t("ai.document.statusParsing"), type: "warning" as const };
  if (row.index_status === "indexing")
    return { label: t("ai.document.statusIndexing"), type: "warning" as const };
  if (row.parse_status === "success")
    return { label: t("ai.document.statusWaitIndex"), type: "info" as const };
  return { label: t("ai.document.statusPending"), type: "info" as const };
};

onMounted(async () => {
  applyRouteQuery();
  try {
    await loadBases();
    basesLoaded = true;
  } catch {
    basesLoaded = false;
    ElMessage.warning(t("ai.document.loadBasesFailed"));
  }
  if (!isActive()) return;
  if (route.query.upload === "1") {
    openUploadDialog();
  }
  await loadData();
  await consumeJumpQuery();
});
</script>

<style scoped>
.document-card {
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-panel);
}

.document-card :deep(.el-card__body) {
  padding: 22px 24px;
}

.toolbar {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 8px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--fa-color-border);
}

.base-select {
  width: 220px;
}

.upload-base-select {
  width: 100%;
}

.pagination {
  justify-content: flex-end;
  margin-top: 18px;
}

.table-scroll-hint {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--fa-color-text-muted);
}

.processing-hint {
  margin: 0 0 12px;
  font-size: 13px;
  color: var(--fa-color-text-muted);
}

@media (width <= 800px) {
  .toolbar,
  .toolbar :deep(.el-form),
  .toolbar :deep(.el-form-item),
  .base-select {
    width: 100%;
  }

  .toolbar :deep(.el-form-item) {
    margin-right: 0;
  }

  .pagination {
    flex-wrap: wrap;
    gap: 8px;
    justify-content: flex-start;
  }

  .document-card :deep(.el-card__body) {
    padding: 16px;
  }
}
</style>
