<template>
  <div class="knowledge-page">
    <FaAiPageHeader :title="t('ai.knowledge.title')" :description="t('ai.knowledge.description')">
      <template #actions>
        <ElButton type="primary" :icon="Plus" @click="openCreate">{{
          t("ai.knowledge.createBtn")
        }}</ElButton>
      </template>
    </FaAiPageHeader>
    <ElCard shadow="never" class="knowledge-card">
      <div class="toolbar">
        <ElForm :inline="true" :model="query" class="query-form">
          <ElFormItem :label="t('ai.knowledge.nameLabel')">
            <ElInput
              v-model="query.name"
              clearable
              :placeholder="t('ai.knowledge.namePlaceholder')"
              @keyup.enter="loadData()"
            />
          </ElFormItem>
          <ElFormItem :label="t('ai.knowledge.statusLabel')">
            <ElSelect
              v-model="query.is_enabled"
              clearable
              :placeholder="t('ai.knowledge.statusPlaceholder')"
              class="status-select"
            >
              <ElOption :label="t('ai.common.enabled')" :value="true" />
              <ElOption :label="t('ai.common.disabled')" :value="false" />
            </ElSelect>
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
        :title="loadError ? t('ai.knowledge.loadErrorTitle') : t('ai.knowledge.pollingPausedTitle')"
        :description="t('ai.knowledge.statusNoticeDesc')"
      >
        <template #action
          ><ElButton :loading="loading" @click="loadData()">{{
            t("ai.knowledge.refreshStatus")
          }}</ElButton></template
        >
      </FaAsyncState>
      <FaAsyncState
        v-if="loading || (!rows.length && !loadError)"
        :state="loading ? 'loading' : 'empty'"
        :title="loading ? undefined : t('ai.knowledge.emptyTitle')"
        :description="t('ai.knowledge.emptyDesc')"
      />
      <template v-if="!loading && rows.length">
        <p v-if="isNarrowViewport" class="table-scroll-hint">{{ t("ai.common.scrollHint") }}</p>
        <ElTable :data="rows" row-key="id">
          <ElTableColumn
            prop="name"
            :label="t('ai.knowledge.colName')"
            min-width="180"
            show-overflow-tooltip
          />
          <ElTableColumn
            prop="description"
            :label="t('ai.knowledge.colDescription')"
            min-width="180"
            show-overflow-tooltip
          />
          <ElTableColumn
            prop="document_count"
            :label="t('ai.knowledge.colDocumentCount')"
            width="90"
          />
          <ElTableColumn :label="t('ai.knowledge.colIndexStatus')" min-width="180">
            <template #default="{ row }">
              <div class="index-status">
                <ElTag type="success" effect="plain">{{
                  t("ai.knowledge.indexIndexed", { count: row.indexed_document_count })
                }}</ElTag>
                <ElTag type="warning" effect="plain">{{
                  t("ai.knowledge.indexIndexing", { count: row.indexing_document_count })
                }}</ElTag>
                <ElTag type="danger" effect="plain">{{
                  t("ai.knowledge.indexFailed", { count: row.failed_document_count })
                }}</ElTag>
              </div>
            </template>
          </ElTableColumn>
          <ElTableColumn prop="is_enabled" :label="t('ai.knowledge.colStatus')" width="90">
            <template #default="{ row }">
              <ElTag :type="row.is_enabled ? 'success' : 'info'">
                {{ row.is_enabled ? t("ai.common.enabled") : t("ai.common.disabled") }}
              </ElTag>
            </template>
          </ElTableColumn>
          <ElTableColumn
            prop="created_time"
            :label="t('ai.knowledge.colCreatedTime')"
            width="165"
            show-overflow-tooltip
          />
          <!-- @vue-generic {KnowledgeBase} -->
          <ElTableColumn
            :label="t('ai.common.actions')"
            width="270"
            :fixed="isNarrowViewport ? false : 'right'"
          >
            <template #default="{ row }">
              <div class="action-buttons">
                <ElButton type="primary" link :icon="Upload" @click="goUploadDocuments(row)">
                  {{ t("ai.knowledge.uploadDocuments") }}
                </ElButton>
                <ElButton type="primary" link :icon="Document" @click="goViewDocuments(row)">
                  {{ t("ai.knowledge.viewDocuments") }}
                </ElButton>
                <ElDropdown trigger="click" @command="(command) => handleRowAction(command, row)">
                  <ElButton type="primary" link :icon="MoreFilled">{{
                    t("ai.common.more")
                  }}</ElButton>
                  <template #dropdown>
                    <ElDropdownMenu>
                      <ElDropdownItem command="retrieve" :icon="Search">{{
                        t("ai.knowledge.retrievalTest")
                      }}</ElDropdownItem>
                      <ElDropdownItem command="edit" :icon="EditPen">{{
                        t("ai.common.edit")
                      }}</ElDropdownItem>
                      <ElDropdownItem command="delete" :icon="Delete" divided>{{
                        t("ai.common.delete")
                      }}</ElDropdownItem>
                    </ElDropdownMenu>
                  </template>
                </ElDropdown>
              </div>
            </template>
          </ElTableColumn>
        </ElTable>

        <ElPagination
          v-model:current-page="query.page_no"
          v-model:page-size="query.page_size"
          class="pagination"
          :layout="
            isNarrowViewport ? 'total, prev, pager, next' : 'total, sizes, prev, pager, next'
          "
          :pager-count="isNarrowViewport ? 5 : 7"
          :total="total"
          @size-change="loadData()"
          @current-change="loadData()"
        />
      </template>
    </ElCard>

    <ElDialog
      v-model="dialogVisible"
      :title="editingId ? t('ai.knowledge.editDialogTitle') : t('ai.knowledge.createDialogTitle')"
      width="min(92vw, 560px)"
    >
      <ElForm
        ref="formRef"
        :model="form"
        :rules="rules"
        label-width="92px"
        :label-position="isNarrowViewport ? 'top' : 'right'"
      >
        <ElFormItem :label="t('ai.knowledge.nameLabel')" prop="name">
          <ElInput v-model="form.name" maxlength="100" show-word-limit />
        </ElFormItem>
        <ElFormItem :label="t('ai.knowledge.colDescription')">
          <ElInput
            v-model="form.description"
            type="textarea"
            :rows="4"
            maxlength="500"
            show-word-limit
          />
        </ElFormItem>
        <ElFormItem :label="t('ai.knowledge.statusLabel')">
          <ElSwitch v-model="form.is_enabled" />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="dialogVisible = false">{{ t("ai.common.cancel") }}</ElButton>
        <ElButton type="primary" :loading="saving" @click="submit">{{
          t("ai.common.save")
        }}</ElButton>
      </template>
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from "element-plus";
import {
  Delete,
  Document,
  EditPen,
  MoreFilled,
  Plus,
  Refresh,
  Search,
  Upload,
} from "@element-plus/icons-vue";
import { useRouter } from "vue-router";
import { useMediaQuery } from "@vueuse/core";
import KnowledgeAPI, {
  type KnowledgeBase,
  type KnowledgeBaseForm,
} from "@/api/module_ai/knowledge";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { useIndexingList } from "../useIndexingList";
import { t } from "@/locales";

defineOptions({ name: "AiKnowledge" });

const router = useRouter();
const isNarrowViewport = useMediaQuery("(max-width: 800px)");
const saving = ref(false);
const dialogVisible = ref(false);
const editingId = ref<number | null>(null);
const formRef = ref<FormInstance>();

const query = reactive({
  page_no: 1,
  page_size: 10,
  name: "",
  is_enabled: undefined as boolean | undefined,
});

const form = reactive<KnowledgeBaseForm>({
  name: "",
  description: "",
  is_enabled: true,
});

const rules = computed<FormRules>(() => ({
  name: [{ required: true, message: t("ai.knowledge.nameRequired"), trigger: "blur" }],
}));

const { rows, total, loading, loadError, pollingPaused, loadData } = useIndexingList(
  async () => (await KnowledgeAPI.listKnowledgeBase({ ...query })).data?.data,
  (row) => row.indexing_document_count > 0
);

const resetQuery = () => {
  query.page_no = 1;
  query.name = "";
  query.is_enabled = undefined;
  loadData();
};

const openCreate = () => {
  editingId.value = null;
  Object.assign(form, { name: "", description: "", is_enabled: true });
  dialogVisible.value = true;
  void nextTick(() => formRef.value?.clearValidate());
};

const openUpdate = (row: KnowledgeBase) => {
  editingId.value = row.id || null;
  Object.assign(form, {
    name: row.name,
    description: row.description || "",
    is_enabled: row.is_enabled,
  });
  dialogVisible.value = true;
  void nextTick(() => formRef.value?.clearValidate());
};

const submit = async () => {
  const valid = await formRef.value?.validate().catch(() => false);
  if (!valid) return;
  saving.value = true;
  try {
    let created: KnowledgeBase | undefined;
    if (editingId.value) {
      await KnowledgeAPI.updateKnowledgeBase(editingId.value, form);
      ElMessage.success(t("ai.common.saveSuccess"));
    } else {
      const res = await KnowledgeAPI.createKnowledgeBase(form);
      created = res.data?.data;
    }
    dialogVisible.value = false;
    await loadData();
    if (created?.id) {
      try {
        await ElMessageBox.confirm(
          t("ai.knowledge.uploadPromptMessage"),
          t("ai.knowledge.uploadPromptTitle"),
          {
            confirmButtonText: t("ai.knowledge.uploadPromptConfirm"),
            cancelButtonText: t("ai.knowledge.uploadPromptCancel"),
            type: "success",
          }
        );
        goUploadDocuments(created);
      } catch {
        ElMessage.success(t("ai.knowledge.createdSuccess"));
      }
    }
  } finally {
    saving.value = false;
  }
};

const goUploadDocuments = (row: KnowledgeBase) => {
  if (!row.id) return;
  router.push({ path: "/ai/document", query: { knowledge_base_id: row.id, upload: "1" } });
};

const goViewDocuments = (row: KnowledgeBase) => {
  if (!row.id) return;
  router.push({ path: "/ai/document", query: { knowledge_base_id: row.id } });
};

const goRetrievalTest = (row: KnowledgeBase) => {
  if (!row.id) return;
  router.push({ path: "/ai/retrieval", query: { knowledge_base_id: row.id } });
};

const handleRowAction = (command: string, row: KnowledgeBase) => {
  if (command === "retrieve") goRetrievalTest(row);
  if (command === "edit") openUpdate(row);
  if (command === "delete") void remove(row);
};

const remove = async (row: KnowledgeBase) => {
  if (!row.id) return;
  try {
    await ElMessageBox.confirm(
      t("ai.knowledge.deleteConfirmMessage", { name: row.name }),
      t("ai.common.deleteConfirmTitle"),
      { type: "warning" }
    );
    await KnowledgeAPI.deleteKnowledgeBase([row.id]);
    ElMessage.success(t("ai.common.deleteSuccess"));
    await loadData();
  } catch (error: unknown) {
    if (error === "cancel" || error === "close") return;
  }
};

onMounted(loadData);
</script>

<style scoped>
.knowledge-page {
  min-width: 0;
}

.knowledge-card {
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-panel);
}

.knowledge-card :deep(.el-card__body) {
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

.query-form {
  flex: 1;
}

.status-select {
  width: 120px;
}

.index-status {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.action-buttons {
  display: flex;
  gap: 6px;
  align-items: center;
  white-space: nowrap;
}

.action-buttons :deep(.el-button) {
  margin-left: 0;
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

@media (width <= 800px) {
  .toolbar {
    flex-direction: column;
    width: 100%;
  }

  .query-form,
  .status-select,
  .toolbar :deep(.el-form-item) {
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

  .knowledge-card :deep(.el-card__body) {
    padding: 16px;
  }
}
</style>
