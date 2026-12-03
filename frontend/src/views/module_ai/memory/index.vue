<!-- AI 会话记录：Art + useTable -->
<template>
  <div class="fa-full-height session-page">
    <FaAiPageHeader
      :title="t('ai.sessionRecord.title')"
      :description="t('ai.sessionRecord.description')"
    />

    <FaSearchBar
      v-show="showSearchBar"
      ref="searchBarRef"
      v-model="searchForm"
      :items="memorySearchItems"
      :rules="searchBarRules"
      :is-expand="false"
      :show-expand="true"
      :show-reset="true"
      :show-search="true"
      :disabled-search="false"
      :default-expanded="false"
      include-audit
      @search="handleSearchBarSearch"
      @reset="onResetSearch"
    />

    <ElCard
      shadow="never"
      class="fa-table-card"
      :style="{ 'margin-top': showSearchBar ? '12px' : '0' }"
    >
      <FaTableHeader
        v-model:columns="columnChecks"
        v-model:showSearchBar="showSearchBar"
        :loading="loading"
        @refresh="refreshData"
      >
        <template #left>
          <FaTableHeaderLeft
            :remove-ids="selectedIds"
            :perm-create="['module_ai:chat:create']"
            :perm-delete="['module_ai:session:delete']"
            :delete-loading="batchDeleting"
            :create-loading="createLoading"
            @add="handleAdd"
            @delete="handleBatchDelete"
          />
        </template>
      </FaTableHeader>

      <FaTable
        ref="faTableRef"
        row-key="id"
        :loading="loading"
        :data="data"
        :columns="columns"
        :pagination="pagination"
        :error="error ? { message: t('ai.sessionRecord.loadError') } : null"
        :empty-text="t('ai.sessionRecord.emptyText')"
        @retry="refreshData"
        @selection-change="onTableSelectionChange"
        @pagination:size-change="handleSizeChange"
        @pagination:current-change="handleCurrentChange"
      >
        <template #memory-title="{ row }">
          <ElInput
            v-if="editingRowId === row.id"
            ref="titleInputRef"
            v-model="editingTitle"
            size="small"
            @blur="handleSaveTitle(row)"
            @keyup.enter="handleSaveTitle(row)"
          />
          <button
            v-else
            type="button"
            class="editable-cell"
            :aria-label="
              t('ai.sessionRecord.renameAria', {
                title: row.title || t('ai.sessionRecord.unnamedSession'),
              })
            "
            @click="handleEditTitle(row)"
          >
            {{ row.title || t("ai.sessionRecord.unnamedSession") }}
            <ElIcon class="edit-icon"><Edit /></ElIcon>
          </button>
        </template>
      </FaTable>
    </ElCard>

    <FaDialog
      v-model="dialogVisible.visible"
      :title="dialogTitle"
      width="min(92vw, 920px)"
      dialog-class="session-detail-dialog"
      modal-class="session-detail-dialog"
      :form-mode="dialogVisible.type"
      :confirm-loading="submitLoading"
      @cancel="handleCloseDialog"
      @confirm="dialogVisible.type === 'detail' ? handleCloseDialog() : handleSubmit()"
    >
      <template v-if="dialogVisible.type === 'detail'">
        <ElScrollbar max-height="70vh" :view-style="{ overflowX: 'hidden' }">
          <FaDescriptions
            :column="isNarrowViewport ? 1 : 2"
            :data="detailFormData"
            :items="memoryDetailItems"
            :scrollbar="false"
          >
            <template #metadata="{ row }">
              <pre v-if="row?.metadata">{{ JSON.stringify(row?.metadata, null, 2) }}</pre>
              <span v-else>{{ t("ai.common.none") }}</span>
            </template>
          </FaDescriptions>

          <ElDivider content-position="left">{{
            t("ai.sessionRecord.messageTimelineDivider")
          }}</ElDivider>
          <ElTimeline v-if="detailFormData.messages && detailFormData.messages.length > 0">
            <ElTimelineItem
              v-for="(msg, index) in detailFormData.messages"
              :key="index"
              :type="msg.role === 'user' ? 'primary' : 'success'"
              :icon="msg.role === 'user' ? 'User' : 'ChatDotRound'"
            >
              <div class="message-item">
                <div class="message-header">
                  <ElTag size="small" :type="msg.role === 'user' ? 'primary' : 'success'">
                    {{
                      msg.role === "user"
                        ? t("ai.sessionRecord.roleUser")
                        : t("ai.sessionRecord.roleAssistant")
                    }}
                  </ElTag>
                  <span v-if="msg.created_at" class="message-time">
                    {{ formatMsgTime(msg.created_at) }}
                  </span>
                </div>
                <div class="message-content">{{ msg.content }}</div>
              </div>
            </ElTimelineItem>
          </ElTimeline>
          <ElEmpty v-else :description="t('ai.sessionRecord.emptyMessages')" :image-size="60" />
        </ElScrollbar>
      </template>
      <template v-else>
        <FaForm
          :key="memoryFormRenderKey"
          ref="dataFormRef"
          v-model="formData"
          :items="memoryDialogFormItems"
          :rules="rules"
          label-suffix=":"
          :label-width="100"
          :label-position="isNarrowViewport ? 'top' : 'right'"
          :span="24"
          :gutter="16"
          :show-reset="false"
          :show-submit="false"
          class="crud-dialog-art-form"
        />
      </template>
    </FaDialog>
  </div>
</template>

<script setup lang="ts">
defineOptions({
  name: "ChatSession",
  inheritAttrs: false,
});

import { ref, computed, nextTick } from "vue";
import { useMediaQuery } from "@vueuse/core";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import { Edit } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import AiChatAPI, { type ChatSession, type ChatSessionDetail } from "@/api/module_ai/chat";
import { useTable } from "@/hooks/core/useTable";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { confirmDelete, confirmBatchDelete } from "@/hooks/core/useConfirm";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type FaForm from "@/components/forms/fa-form/index.vue";
import type { DescriptionsItem } from "@/components/others/fa-descriptions/index.vue";
import type { ColumnOption } from "@/types/component";
import { useAuth } from "@/hooks/core/useAuth";
import { formatToDateTime, renderTableOperationCell, type TableOperationAction } from "@utils";
import { t } from "@/locales";

type MemorySearchForm = {
  title?: string;
  created_at?: string[];
  updated_at?: string[];
};

const isNarrowViewport = useMediaQuery("(max-width: 640px)");

function buildMemoryReplaceParams(u: MemorySearchForm): Record<string, unknown> {
  return {
    title: u.title,
    created_at: Array.isArray(u.created_at) && u.created_at.length === 2 ? u.created_at : undefined,
    updated_at: Array.isArray(u.updated_at) && u.updated_at.length === 2 ? u.updated_at : undefined,
  };
}

const searchForm = ref<MemorySearchForm>({
  title: undefined,
  created_at: undefined,
  updated_at: undefined,
});

const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const { hasAuth } = useAuth();

const memorySearchItems = computed<SearchFormItem[]>(() => [
  {
    label: t("ai.sessionRecord.titleLabel"),
    key: "title",
    type: "input",
    placeholder: t("ai.sessionRecord.titlePlaceholder"),
    clearable: true,
    span: 6,
  },
]);

const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const submitLoading = ref(false);
const memoryFormRenderKey = ref(0);

const memoryDialogFormItems = computed<FormItem[]>(() => [
  {
    label: t("ai.sessionRecord.titleLabel"),
    key: "title",
    type: "input",
    span: 24,
    props: { placeholder: t("ai.sessionRecord.titlePlaceholder"), maxlength: 100 },
  },
]);
const titleInputRef = ref();
const editingRowId = ref<string | null>(null);
const editingTitle = ref("");

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const { selectedIds, batchDeleting, onTableSelectionChange } = useTableSelection<ChatSession>();

const createLoading = ref(false);

async function deleteSessionRow(id: string) {
  try {
    await confirmDelete();
    await AiChatAPI.deleteSession([id]);
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  }
}

async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (ids.length === 0) return;
  try {
    await confirmBatchDelete(ids.length);
    batchDeleting.value = true;
    await AiChatAPI.deleteSession(ids as unknown as string[]);
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  } finally {
    batchDeleting.value = false;
  }
}

const {
  columns,
  columnChecks,
  data,
  loading,
  error,
  pagination,
  getData,
  replaceSearchParams,
  resetSearchParams,
  handleSizeChange,
  handleCurrentChange,
  refreshData,
  refreshCreate,
  refreshRemove,
} = useTable({
  core: {
    apiFn: AiChatAPI.getSessionList,
    apiParams: {
      page_no: 1,
      page_size: 10,
    },
    columnsFactory: (): ColumnOption<ChatSession>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: t("ai.sessionRecord.colIndex") },
      {
        prop: "session_id",
        label: t("ai.sessionRecord.colSessionId"),
        minWidth: 180,
        showOverflowTooltip: true,
      },
      {
        prop: "title",
        label: t("ai.sessionRecord.titleLabel"),
        minWidth: 200,
        useSlot: true,
        slotName: "memory-title",
      },
      {
        prop: "user_id",
        label: t("ai.sessionRecord.colUserId"),
        minWidth: 120,
        visible: false,
      },
      {
        prop: "team_id",
        label: t("ai.sessionRecord.colTeamId"),
        minWidth: 120,
        visible: false,
      },
      {
        prop: "agent_id",
        label: "Agent ID",
        minWidth: 120,
        showOverflowTooltip: true,
        visible: false,
      },
      {
        prop: "summary",
        label: t("ai.sessionRecord.colSummary"),
        minWidth: 200,
        showOverflowTooltip: true,
        visible: false,
      },
      {
        prop: "message_count",
        label: t("ai.sessionRecord.colMessageCount"),
        width: 100,
        align: "center",
      },
      {
        prop: "created_time",
        label: t("ai.sessionRecord.colCreatedTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "updated_time",
        label: t("ai.sessionRecord.colUpdatedTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "operation",
        label: t("ai.common.actions"),
        width: 160,
        fixed: "right",
        align: "right",
        formatter: (row: ChatSession) => formatMemoryOperationCell(row),
      },
    ],
  },
});

const formData = ref({
  id: undefined as string | undefined,
  title: "",
});

const { dialogVisible, closeDialog } = useCrudDialog();
const dialogTitle = computed(() =>
  dialogVisible.type === "detail"
    ? t("ai.sessionRecord.dialogDetailTitle")
    : t("ai.sessionRecord.dialogCreateTitle")
);

const detailFormData = ref<Partial<ChatSessionDetail>>({});

const memoryDetailItems = computed<DescriptionsItem[]>(() => [
  { label: t("ai.sessionRecord.colSessionId"), prop: "session_id" },
  { label: t("ai.sessionRecord.titleLabel"), prop: "title" },
  { label: t("ai.sessionRecord.colUserId"), prop: "user_id", span: 1 },
  { label: t("ai.sessionRecord.colTeamId"), prop: "team_id", span: 1 },
  { label: "Agent ID", prop: "agent_id", span: 1 },
  { label: t("ai.sessionRecord.colCreatedTime"), prop: "created_time", span: 1 },
  { label: t("ai.sessionRecord.colUpdatedTime"), prop: "updated_time", span: 1 },
  { label: t("ai.sessionRecord.colMessageCount"), prop: "message_count", span: 1 },
  { label: t("ai.sessionRecord.colSummary"), prop: "summary" },
  { label: t("ai.sessionRecord.metadataLabel"), prop: "metadata", slot: "metadata" },
]);

const rules = computed(() => ({
  title: [{ required: true, message: t("ai.sessionRecord.titlePlaceholder"), trigger: "blur" }],
}));

const initialFormData = {
  id: undefined as string | undefined,
  title: "",
};

function formatMsgTime(timestamp: number | null): string {
  if (!timestamp) return "";
  return formatToDateTime(new Date(timestamp * 1000));
}

async function handleSearchBarSearch(params: MemorySearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams(buildMemoryReplaceParams(params));
  getData();
}

async function onResetSearch() {
  searchForm.value = {
    title: undefined,
    created_at: undefined,
    updated_at: undefined,
  };
  await resetSearchParams();
}

async function resetForm() {
  dataFormRef.value?.resetFields();
  dataFormRef.value?.clearValidate();
  Object.assign(formData.value, initialFormData);
}

async function handleCloseDialog() {
  closeDialog();
  await resetForm();
}

async function handleAdd() {
  createLoading.value = true;
  try {
    await handleOpenDialog("create");
  } finally {
    createLoading.value = false;
  }
}

async function handleOpenDialog(type: "create" | "detail", id?: string) {
  await resetForm();
  dialogVisible.type = type;
  if (id) {
    const response = await AiChatAPI.getSessionDetail(id);
    if (type === "detail") {
      dialogVisible.title = t("ai.sessionRecord.dialogDetailTitle");
      detailFormData.value = response.data.data ?? {};
    }
  } else {
    dialogVisible.title = t("ai.sessionRecord.dialogCreateTitle");
    formData.value.id = undefined;
  }
  memoryFormRenderKey.value += 1;
  dialogVisible.visible = true;
}

function buildMemoryRowActions(row: ChatSession): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "detail",
      label: t("ai.common.detail"),
      artType: "view",
      perm: "module_ai:session:detail",
      run: () => {
        void handleOpenDialog("detail", row.id);
      },
    },
    {
      key: "delete",
      label: t("ai.common.delete"),
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_ai:session:delete",
      run: () => {
        deleteSessionRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatMemoryOperationCell(row: ChatSession) {
  return renderTableOperationCell(buildMemoryRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 memory-table-actions",
  });
}

function handleEditTitle(row: ChatSession) {
  editingRowId.value = row.id;
  editingTitle.value = row.title || "";
  nextTick(() => {
    titleInputRef.value?.focus?.();
  });
}

async function handleSaveTitle(row: ChatSession) {
  if (editingRowId.value !== row.id) return;

  const newTitle = editingTitle.value.trim();
  if (!newTitle) {
    ElMessage.warning(t("ai.sessionRecord.titleEmptyWarning"));
    return;
  }

  if (newTitle === row.title) {
    editingRowId.value = null;
    return;
  }

  try {
    await AiChatAPI.updateSession(row.id, { title: newTitle });
    row.title = newTitle;
    editingRowId.value = null;
  } catch (error: unknown) {
    console.error(error);
    ElMessage.error(t("ai.sessionRecord.updateFailed"));
  }
}

async function handleSubmit() {
  const form = dataFormRef.value;
  if (!form) return;
  const valid = await Promise.resolve(form.validate()).catch(() => false);
  if (!valid) return;

  submitLoading.value = true;
  try {
    await AiChatAPI.createSession({ title: formData.value.title });
    dialogVisible.visible = false;
    await resetForm();
    await refreshCreate();
  } catch (error: unknown) {
    console.error(error);
  } finally {
    submitLoading.value = false;
  }
}
</script>

<style lang="scss" scoped>
.edit-icon {
  font-size: 12px;
  opacity: 1;
  transition: opacity 0.2s;
}

.editable-cell {
  display: flex;
  gap: 8px;
  align-items: center;
  max-width: 100%;
  padding: 4px 0;
  font: inherit;
  color: var(--fa-color-text);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;

  &:focus-visible {
    outline: 2px solid var(--theme-color);
    outline-offset: 2px;
  }

  &:hover {
    color: var(--el-color-primary);

    .edit-icon {
      opacity: 1;
    }
  }
}

.message-item {
  .message-header {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-bottom: 8px;
  }

  .message-time {
    font-size: 12px;
    color: var(--el-text-color-secondary);
  }

  .message-content {
    padding: 8px 12px;
    word-break: break-all;
    white-space: pre-wrap;
    background: var(--el-fill-color-light);
    border-radius: 4px;
  }
}

pre {
  max-height: 200px;
  padding: 8px;
  margin: 0;
  overflow: auto;
  font-size: 12px;
  background: var(--el-fill-color-light);
  border-radius: 4px;
}

:deep(.session-detail-dialog .el-dialog__body) {
  max-height: 60vh;
  padding: 20px;
  overflow-y: auto;
}
</style>
