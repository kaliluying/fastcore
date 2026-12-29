<template>
  <ElDialog
    :model-value="!!document"
    :title="document?.file_name || t('ai.documentInspector.fallbackTitle')"
    width="min(94vw, 860px)"
    @update:model-value="!$event && emit('close')"
  >
    <p v-if="document?.id != null" class="document-meta fa-num">
      {{ t("ai.documentInspector.documentId", { id: document.id }) }}
    </p>
    <div class="inspector-actions">
      <ElButton :loading="downloading" @click="download">{{
        t("ai.documentInspector.downloadOriginal")
      }}</ElButton>
      <ElButton :type="editing ? undefined : 'primary'" @click="showChunks">{{
        t("ai.documentInspector.allChunks")
      }}</ElButton>
      <ElButton v-if="canMaintain" :disabled="busy" :loading="contentLoading" @click="edit">{{
        t("ai.documentInspector.editFullText")
      }}</ElButton>
      <ElUpload
        v-if="canMaintain"
        :http-request="replace"
        :show-file-list="false"
        :disabled="busy || saving"
        :before-upload="beforeUpload"
        :accept="DOCUMENT_ACCEPT"
      >
        <ElButton :disabled="busy" :loading="saving">{{
          t("ai.documentInspector.replaceFile")
        }}</ElButton>
      </ElUpload>
    </div>
    <p v-if="document?.replacement_pending" role="status" class="document-hint">
      {{ t("ai.documentInspector.replacementPendingHint") }}
    </p>
    <FaAsyncState
      v-if="error"
      state="error"
      :title="t('ai.documentInspector.loadErrorTitle')"
      :description="t('ai.documentInspector.loadErrorDesc')"
    >
      <template #action
        ><ElButton @click="editing ? edit() : loadChunks()">{{
          t("ai.common.retry")
        }}</ElButton></template
      >
    </FaAsyncState>
    <template v-if="editing">
      <p class="document-hint">
        {{ t("ai.documentInspector.editHint") }}
      </p>
      <ElInput
        v-model="content"
        type="textarea"
        :rows="16"
        :maxlength="2000000"
        :aria-label="t('ai.documentInspector.fullTextAria')"
        :disabled="contentLoading || saving"
      />
      <div class="save-actions">
        <ElButton
          type="primary"
          :loading="saving"
          :disabled="busy || contentLoading || !!error || !content.trim()"
          @click="save"
          >{{ t("ai.documentInspector.saveCorrectionAndReindex") }}</ElButton
        >
      </div>
    </template>
    <template v-else>
      <FaAsyncState
        v-if="loading || (!chunks.length && !error)"
        :state="loading ? 'loading' : 'empty'"
        :title="t('ai.documentInspector.emptyChunksTitle')"
        :description="t('ai.documentInspector.emptyChunksDesc')"
      />
      <div v-else-if="!error" ref="chunksContainer" class="document-chunks">
        <section v-for="chunk in chunks" :key="chunk.id" class="document-chunk">
          <header class="document-chunk__header">
            <h3 class="document-chunk__title fa-num">
              {{
                t("ai.documentInspector.chunkHeading", {
                  index: chunk.chunk_index,
                  chars: chunk.token_count,
                })
              }}
            </h3>
          </header>
          <pre class="document-chunk__content">{{ chunk.content }}</pre>
        </section>
      </div>
      <ElPagination
        v-if="total"
        v-model:current-page="pageNo"
        v-model:page-size="pageSize"
        class="document-pagination"
        background
        :page-sizes="[10, 20, 50]"
        :pager-count="isNarrowViewport ? 5 : 7"
        :layout="
          isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next, jumper'
        "
        :total="total"
        @size-change="handleSizeChange"
        @current-change="loadChunks"
      />
    </template>
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { ElMessage, ElMessageBox, type UploadRequestOptions } from "element-plus";
import { useAuth } from "@/hooks/core/useAuth";
import KnowledgeAPI, {
  type KnowledgeDocument,
  type KnowledgeChunk,
} from "@/api/module_ai/knowledge";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { saveBlobDownload } from "@/utils/common";
import { DOCUMENT_ACCEPT, DOCUMENT_FORMAT_LABEL, isSupportedDocument } from "../documentFormats";
import { t } from "@/locales";

const props = defineProps<{ document: KnowledgeDocument | null }>();
const emit = defineEmits<{ close: []; changed: [] }>();
const { hasAuth } = useAuth();
const canMaintain = computed(() => hasAuth("module_ai:document:create"));
const busy = computed(
  () => props.document?.index_status === "indexing" || props.document?.index_status === "pending"
);
const isNarrowViewport = useMediaQuery("(max-width: 800px)");
const chunks = ref<KnowledgeChunk[]>([]);
const chunksContainer = ref<HTMLElement | null>(null);
const total = ref(0);
const pageNo = ref(1);
const pageSize = ref(10);
const loading = ref(false);
const contentLoading = ref(false);
const downloading = ref(false);
const saving = ref(false);
const editing = ref(false);
const error = ref(false);
const content = ref("");
let sequence = 0;

const reset = () => {
  sequence++;
  loading.value = false;
  contentLoading.value = false;
  chunks.value = [];
  total.value = 0;
  pageNo.value = 1;
  pageSize.value = 10;
  editing.value = false;
  error.value = false;
  content.value = "";
};
const loadChunks = async () => {
  const id = props.document?.id;
  if (!id) return;
  const request = ++sequence;
  loading.value = true;
  error.value = false;
  try {
    const response = await KnowledgeAPI.listChunks(id, {
      page_no: pageNo.value,
      page_size: pageSize.value,
    });
    if (request !== sequence) return;
    chunks.value = response.data.data.items;
    total.value = response.data.data.total;
    if (chunksContainer.value) chunksContainer.value.scrollTop = 0;
  } catch {
    if (request === sequence) error.value = true;
  } finally {
    if (request === sequence) loading.value = false;
  }
};
const handleSizeChange = () => {
  pageNo.value = 1;
  void loadChunks();
};
const showChunks = () => {
  contentLoading.value = false;
  editing.value = false;
  void loadChunks();
};
const edit = async () => {
  const id = props.document?.id;
  if (!id) return;
  const request = ++sequence;
  editing.value = true;
  content.value = "";
  contentLoading.value = true;
  error.value = false;
  try {
    const response = await KnowledgeAPI.documentContent(id);
    if (request === sequence) content.value = response.data.data;
  } catch {
    if (request === sequence) error.value = true;
  } finally {
    if (request === sequence) contentLoading.value = false;
  }
};
const download = async () => {
  const document = props.document;
  if (!document?.id || downloading.value) return;
  downloading.value = true;
  try {
    const response = await KnowledgeAPI.downloadDocument(document.id);
    saveBlobDownload(response.data, document.file_name);
  } finally {
    downloading.value = false;
  }
};
const beforeUpload = (file: File) => {
  if (!isSupportedDocument(file.name) || file.size > 10 * 1024 * 1024) {
    ElMessage.error(
      t("ai.documentInspector.unsupportedReplaceFile", { formats: DOCUMENT_FORMAT_LABEL })
    );
    return false;
  }
  return true;
};
const replace = async (options: UploadRequestOptions) => {
  const id = props.document?.id;
  if (!id || busy.value || saving.value) return;
  try {
    await ElMessageBox.confirm(
      t("ai.documentInspector.replaceConfirmMessage"),
      t("ai.documentInspector.replaceConfirmTitle"),
      { type: "warning" }
    );
  } catch {
    return;
  }
  saving.value = true;
  try {
    const form = new FormData();
    form.append("file", options.file);
    await KnowledgeAPI.replaceDocument(id, form);
    ElMessage.success(t("ai.documentInspector.replaceAccepted"));
    emit("changed");
    emit("close");
  } finally {
    saving.value = false;
  }
};
const save = async () => {
  const id = props.document?.id;
  if (!id || busy.value || saving.value || !content.value.trim()) return;
  try {
    await ElMessageBox.confirm(
      t("ai.documentInspector.saveConfirmMessage"),
      t("ai.documentInspector.saveConfirmTitle"),
      { type: "warning" }
    );
  } catch {
    return;
  }
  saving.value = true;
  try {
    await KnowledgeAPI.updateDocumentContent(id, content.value);
    ElMessage.success(t("ai.documentInspector.saveAccepted"));
    emit("changed");
    emit("close");
  } finally {
    saving.value = false;
  }
};
watch(
  () => props.document?.id,
  (id) => {
    reset();
    if (id) void loadChunks();
  }
);
</script>

<style scoped>
.document-meta {
  margin: 0 0 12px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--fa-color-text-muted);
}

.inspector-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
}

.inspector-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.document-hint {
  line-height: 1.6;
  color: var(--fa-color-text-muted);
}

.document-chunks {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: 58vh;
  padding: 2px 6px 4px 2px;
  overflow-y: auto;
}

.document-chunk {
  flex-shrink: 0;
  overflow: hidden;
  background: var(--fa-color-surface-raised);
  border: 1px solid var(--fa-color-border-strong);
  border-left: 3px solid color-mix(in srgb, var(--theme-color) 70%, var(--fa-color-border-strong));
  border-radius: var(--fa-radius-control);
  box-shadow: var(--fa-soft-shadow);
  transition: border-color var(--fa-motion-control);
}

.document-chunk:hover {
  border-color: color-mix(in srgb, var(--theme-color) 45%, var(--fa-color-border-strong));
  border-left-color: var(--theme-color);
}

.document-chunk__header {
  display: flex;
  align-items: center;
  padding: 8px 14px;
  background: color-mix(in srgb, var(--theme-color) 8%, var(--fa-color-canvas));
  border-bottom: 1px solid var(--fa-color-border);
}

.document-chunk__title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--fa-color-text);
}

.document-chunk__content {
  padding: 12px 14px;
  margin: 0;
  font: inherit;
  font-size: 13px;
  line-height: 1.7;
  color: var(--fa-color-text);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.document-pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 4px;
  align-items: center;
  justify-content: flex-end;
  padding-top: 12px;
  margin-top: 14px;
  border-top: 1px solid var(--fa-color-border);
}

@media (prefers-reduced-motion: reduce) {
  .document-chunk {
    transition: none;
  }
}

.save-actions {
  margin-top: 16px;
}
@media (width <= 800px) {
  .inspector-actions :deep(.el-button) {
    min-height: 44px;
  }

  .document-pagination {
    justify-content: flex-start;
  }
}
</style>
