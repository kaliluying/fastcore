<template>
  <ElDialog
    :model-value="!!document"
    :title="document?.file_name || t('ai.documentInspector.fallbackTitle')"
    width="min(94vw, 860px)"
    @update:model-value="!$event && emit('close')"
  >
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
      <div v-else-if="!error" class="document-chunks">
        <section v-for="chunk in chunks" :key="chunk.id" class="document-chunk">
          <h3>
            {{
              t("ai.documentInspector.chunkHeading", {
                index: chunk.chunk_index,
                chars: chunk.token_count,
              })
            }}
          </h3>
          <pre>{{ chunk.content }}</pre>
        </section>
      </div>
      <ElPagination
        v-if="total"
        v-model:current-page="pageNo"
        :page-size="10"
        :total="total"
        layout="total, prev, next"
        @current-change="loadChunks"
      />
    </template>
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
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
const chunks = ref<KnowledgeChunk[]>([]);
const total = ref(0);
const pageNo = ref(1);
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
    const response = await KnowledgeAPI.listChunks(id, { page_no: pageNo.value, page_size: 10 });
    if (request !== sequence) return;
    chunks.value = response.data.data.items;
    total.value = response.data.data.total;
  } catch {
    if (request === sequence) error.value = true;
  } finally {
    if (request === sequence) loading.value = false;
  }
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
  if (!isSupportedDocument(file.name) || file.size > 50 * 1024 * 1024) {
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
  max-height: 55vh;
  overflow-y: auto;
}

.document-chunk {
  padding: 12px 0 12px 16px;
  border-left: 2px solid var(--fa-color-border-strong);
}

.document-chunk h3 {
  margin: 0 0 8px;
  font-size: 13px;
}

.document-chunk pre {
  margin: 0;
  font: inherit;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.save-actions {
  margin-top: 16px;
}
@media (width <= 800px) {
  .inspector-actions :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
