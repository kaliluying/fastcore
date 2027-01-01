<!-- AI 记忆管理：对 user_preference / fact / work_rule 进行增删改查 -->
<template>
  <div class="fa-full-height memory-page">
    <FaAiPageHeader
      :title="t('ai.memoryManage.title')"
      :description="t('ai.memoryManage.description')"
    />

    <FaSearchBar
      v-show="showSearchBar"
      ref="searchBarRef"
      v-model="searchForm"
      :items="searchItems"
      :rules="searchBarRules"
      :is-expand="false"
      :show-expand="false"
      :show-reset="true"
      :show-search="true"
      :disabled-search="false"
      :default-expanded="true"
      @search="handleSearch"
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
        @refresh="loadData"
      >
        <template #left>
          <FaTableHeaderLeft
            :remove-ids="selectedIds"
            :perm-create="['module_ai:memory:create']"
            :perm-delete="['module_ai:memory:delete']"
            :delete-loading="batchDeleting"
            :create-loading="createLoading"
            @add="handleAdd"
            @delete="handleBatchDelete"
          />
        </template>
      </FaTableHeader>

      <FaAsyncState
        v-if="loadError"
        state="error"
        :title="t('ai.memoryManage.loadErrorTitle')"
        :description="t('ai.memoryManage.loadErrorDesc')"
      >
        <template #action
          ><ElButton :loading="loading" @click="loadData">{{
            t("ai.common.retry")
          }}</ElButton></template
        >
      </FaAsyncState>

      <FaTable
        v-else
        ref="faTableRef"
        row-key="id"
        :loading="loading"
        :data="data"
        :columns="columns"
        :pagination="pagination"
        :empty-text="t('ai.memoryManage.emptyText')"
        @selection-change="onTableSelectionChange"
        @pagination:size-change="handleSizeChange"
        @pagination:current-change="handleCurrentChange"
      >
        <template #memory-type="{ row }">
          <ElTag :type="memoryTypeTag(row.memory_type)" size="small">
            {{ memoryTypeLabel(row.memory_type) }}
          </ElTag>
        </template>
        <template #memory-status="{ row }">
          <ElSwitch
            :model-value="row.is_active"
            size="small"
            :loading="Boolean(togglingIds[row.id])"
            :disabled="!canUpdate || Boolean(togglingIds[row.id])"
            :aria-label="t('ai.memoryManage.toggleAria', { key: row.key })"
            @change="(val: string | number | boolean) => handleToggleActive(row, Boolean(val))"
          />
        </template>
        <template #actions="{ row }">
          <ElButton
            v-auth="'module_ai:memory:update'"
            type="primary"
            link
            size="small"
            @click="handleEdit(row)"
            >{{ t("ai.common.edit") }}</ElButton
          >
          <ElButton
            v-auth="'module_ai:memory:delete'"
            type="danger"
            link
            size="small"
            @click="handleDeleteOne(row)"
            >{{ t("ai.common.delete") }}</ElButton
          >
        </template>
      </FaTable>
    </ElCard>

    <FaDialog
      v-model="dialogVisible.visible"
      :title="dialogTitle"
      width="min(92vw, 600px)"
      :form-mode="dialogVisible.type"
      :confirm-loading="submitLoading"
      @confirm="handleDialogConfirm"
      @closed="handleDialogClosed"
    >
      <ElForm
        ref="formRef"
        :model="formData"
        :rules="formRules"
        label-width="80px"
        :label-position="isNarrowViewport ? 'top' : 'right'"
      >
        <ElFormItem :label="t('ai.memoryManage.memoryTypeLabel')" prop="memory_type">
          <ElSelect v-model="formData.memory_type" class="w-full">
            <ElOption :label="t('ai.memoryManage.typePreference')" value="user_preference" />
            <ElOption :label="t('ai.memoryManage.typeFact')" value="fact" />
            <ElOption :label="t('ai.memoryManage.typeWorkRule')" value="work_rule" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('ai.memoryManage.keyLabel')" prop="key">
          <ElInput
            v-model="formData.key"
            :placeholder="t('ai.memoryManage.keyPlaceholder')"
            maxlength="128"
          />
        </ElFormItem>
        <ElFormItem :label="t('ai.memoryManage.valueLabel')" prop="value">
          <ElInput
            v-model="formData.value"
            type="textarea"
            :rows="4"
            :placeholder="t('ai.memoryManage.valuePlaceholder')"
            maxlength="5000"
            show-word-limit
          />
        </ElFormItem>
        <ElFormItem :label="t('ai.memoryManage.categoryLabel')" prop="category">
          <ElInput
            v-model="formData.category"
            :placeholder="t('ai.memoryManage.categoryPlaceholder')"
            maxlength="64"
          />
        </ElFormItem>
        <ElFormItem :label="t('ai.memoryManage.priorityLabel')" prop="priority">
          <ElInputNumber v-model="formData.priority" :min="0" :max="100" />
          <span class="form-tip">{{ t("ai.memoryManage.priorityTip") }}</span>
        </ElFormItem>
        <ElFormItem :label="t('ai.memoryManage.activeLabel')" prop="is_active">
          <ElSwitch v-model="formData.is_active" />
        </ElFormItem>
      </ElForm>
    </FaDialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch } from "vue";
import { useMediaQuery } from "@vueuse/core";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from "element-plus";
import {
  AiMemoryAPI,
  type AiMemoryItem,
  type MemoryCreatePayload,
  type MemoryType,
} from "@/api/module_ai/memory";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type { ColumnOption } from "@/types/component";
import { useAuth } from "@/hooks/core/useAuth";
import { currentLocale, t } from "@/locales";

defineOptions({ name: "AiMemoryManage" });

const { hasAuth } = useAuth();
const canUpdate = computed(() => hasAuth("module_ai:memory:update"));

// ── 搜索栏 ──
const showSearchBar = ref(true);
const searchForm = ref<{
  memory_type?: string;
  key?: string;
  category?: string;
  is_active?: string;
}>({});
const searchItems = computed<SearchFormItem[]>(() => [
  {
    key: "memory_type",
    label: t("ai.memoryManage.memoryTypeLabel"),
    type: "select",
    options: [
      { label: t("ai.common.all"), value: "" },
      { label: t("ai.memoryManage.typePreference"), value: "user_preference" },
      { label: t("ai.memoryManage.typeFact"), value: "fact" },
      { label: t("ai.memoryManage.typeWorkRule"), value: "work_rule" },
    ],
  },
  {
    key: "category",
    label: t("ai.memoryManage.categoryLabel"),
    type: "input",
    placeholder: t("ai.memoryManage.categoryPlaceholder"),
  },
  {
    key: "key",
    label: t("ai.memoryManage.keySearchLabel"),
    type: "input",
    placeholder: t("ai.memoryManage.keySearchPlaceholder"),
  },
  {
    key: "is_active",
    label: t("ai.memoryManage.activeLabel"),
    type: "select",
    options: [
      { label: t("ai.common.all"), value: "" },
      { label: t("ai.common.enabled"), value: "true" },
      { label: t("ai.common.disabled"), value: "false" },
    ],
  },
]);
const searchBarRules: FormRules = {};

const memoryTypeLabel = (type: string) =>
  (
    ({
      user_preference: t("ai.memoryManage.typePreference"),
      fact: t("ai.memoryManage.typeFact"),
      work_rule: t("ai.memoryManage.typeWorkRule"),
    }) as Record<string, string>
  )[type] || type;

const memoryTypeTag = (type: string): "primary" | "success" | "info" | "warning" | "danger" =>
  (({ user_preference: "primary", fact: "success", work_rule: "warning" }) as const)[
    type as "user_preference" | "fact" | "work_rule"
  ] || "info";

// ── 表格 ──
const loading = ref(false);
const loadError = ref(false);
const isNarrowViewport = useMediaQuery("(max-width: 640px)");
const data = ref<AiMemoryItem[]>([]);
const selectedIds = ref<number[]>([]);
const batchDeleting = ref(false);
const createLoading = ref(false);
const togglingIds = reactive<Record<number, boolean>>({});

const columnLabelKeys: Record<string, string> = {
  memory_type: "ai.memoryManage.colType",
  category: "ai.memoryManage.categoryLabel",
  key: "ai.memoryManage.keyLabel",
  value: "ai.memoryManage.valueLabel",
  priority: "ai.memoryManage.priorityLabel",
  is_active: "ai.memoryManage.activeLabel",
  created_time: "ai.memoryManage.colCreatedTime",
  updated_time: "ai.memoryManage.colUpdatedTime",
};

const columnChecks = ref([
  { prop: "memory_type", label: t("ai.memoryManage.colType"), visible: true },
  { prop: "category", label: t("ai.memoryManage.categoryLabel"), visible: true },
  { prop: "key", label: t("ai.memoryManage.keyLabel"), visible: true },
  { prop: "value", label: t("ai.memoryManage.valueLabel"), visible: true },
  { prop: "priority", label: t("ai.memoryManage.priorityLabel"), visible: true },
  { prop: "is_active", label: t("ai.memoryManage.activeLabel"), visible: true },
  { prop: "created_time", label: t("ai.memoryManage.colCreatedTime"), visible: true },
  { prop: "updated_time", label: t("ai.memoryManage.colUpdatedTime"), visible: true },
]);

watch(currentLocale, () => {
  columnChecks.value = columnChecks.value.map((c) => {
    const labelKey = columnLabelKeys[c.prop];
    return {
      ...c,
      label: labelKey ? t(labelKey) : c.label,
    };
  });
});

const columns = computed<ColumnOption<AiMemoryItem>[]>(() => [
  { type: "selection", width: 50, fixed: "left" },
  ...columnChecks.value
    .filter((c) => c.visible)
    .map((c) => {
      const labelKey = columnLabelKeys[c.prop];
      return {
        prop: c.prop,
        label: labelKey ? t(labelKey) : c.label,
        minWidth: c.prop === "value" ? 250 : c.prop === "key" ? 150 : 100,
        showOverflowTooltip: c.prop === "value",
        useSlot: c.prop === "memory_type" || c.prop === "is_active",
        slotName:
          c.prop === "memory_type"
            ? "memory-type"
            : c.prop === "is_active"
              ? "memory-status"
              : undefined,
      };
    }),
  {
    label: t("ai.common.actions"),
    width: 140,
    fixed: "right",
    useSlot: true,
    slotName: "actions",
  },
]);

const pagination = reactive({
  current: 1,
  size: 20,
  total: 0,
});

// ── 数据加载 ──
async function loadData() {
  loading.value = true;
  loadError.value = false;
  try {
    const res = await AiMemoryAPI.list({
      page_no: pagination.current,
      page_size: pagination.size,
      memory_type: (searchForm.value.memory_type || undefined) as MemoryType | undefined,
      category: searchForm.value.category?.trim() || undefined,
      key: searchForm.value.key?.trim() || undefined,
      is_active:
        searchForm.value.is_active === "true" || searchForm.value.is_active === "false"
          ? searchForm.value.is_active
          : undefined,
    });
    const body = res.data.data;
    data.value = body.items || [];
    pagination.total = body.total || 0;
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
}

function handleSearch() {
  pagination.current = 1;
  loadData();
}
function onResetSearch() {
  searchForm.value = {
    memory_type: "",
    category: "",
    key: "",
    is_active: "",
  };
  handleSearch();
}
function handleSizeChange(val: number) {
  pagination.size = val;
  loadData();
}
function handleCurrentChange(val: number) {
  pagination.current = val;
  loadData();
}
function onTableSelectionChange(rows: AiMemoryItem[]) {
  selectedIds.value = rows.map((row) => row.id);
}

// ── 批量删除 ──
async function handleBatchDelete() {
  if (!selectedIds.value.length) {
    ElMessage.warning(t("ai.memoryManage.selectDeleteWarning"));
    return;
  }
  try {
    await ElMessageBox.confirm(
      t("ai.memoryManage.batchDeleteConfirm", { count: selectedIds.value.length }),
      t("ai.common.deleteConfirmTitle"),
      {
        type: "warning",
      }
    );
    batchDeleting.value = true;
    await AiMemoryAPI.delete(selectedIds.value);
    ElMessage.success(t("ai.memoryManage.batchDeleteSuccess"));
    selectedIds.value = [];
    loadData();
  } catch {
    /* 取消确认或已由全局 HTTP 拦截器提示 */
  } finally {
    batchDeleting.value = false;
  }
}

async function handleDeleteOne(row: AiMemoryItem) {
  try {
    await ElMessageBox.confirm(
      t("ai.memoryManage.deleteOneConfirm"),
      t("ai.common.deleteConfirmTitle"),
      { type: "warning" }
    );
    await AiMemoryAPI.delete([row.id]);
    ElMessage.success(t("ai.common.deleteSuccess"));
    loadData();
  } catch {
    /* 取消确认或已由全局 HTTP 拦截器提示 */
  }
}

// ── 对话框 ──
const dialogVisible = reactive({
  visible: false,
  type: "create" as "create" | "update",
});
const dialogTitle = computed(() =>
  dialogVisible.type === "update"
    ? t("ai.memoryManage.editDialogTitle")
    : t("ai.memoryManage.createDialogTitle")
);
const submitLoading = ref(false);
const formRef = ref<FormInstance>();
const editingId = ref<number | null>(null);

const formData = reactive<MemoryCreatePayload & { memory_type: MemoryType }>({
  memory_type: "fact",
  category: null,
  key: "",
  value: "",
  priority: 0,
  is_active: true,
});

const formRules = computed<FormRules>(() => ({
  memory_type: [{ required: true, message: t("ai.memoryManage.typeRequired"), trigger: "change" }],
  key: [
    {
      required: true,
      whitespace: true,
      message: t("ai.memoryManage.keyRequired"),
      trigger: "blur",
    },
  ],
  value: [
    {
      required: true,
      whitespace: true,
      message: t("ai.memoryManage.valueRequired"),
      trigger: "blur",
    },
  ],
}));

function handleAdd() {
  dialogVisible.type = "create";
  formData.memory_type = "fact";
  formData.category = null;
  formData.key = "";
  formData.value = "";
  formData.priority = 0;
  formData.is_active = true;
  editingId.value = null;
  dialogVisible.visible = true;
}

function handleEdit(row: AiMemoryItem) {
  dialogVisible.type = "update";
  formData.memory_type = row.memory_type;
  formData.category = row.category;
  formData.key = row.key;
  formData.value = row.value;
  formData.priority = row.priority;
  formData.is_active = row.is_active;
  editingId.value = row.id;
  dialogVisible.visible = true;
}

function handleDialogClosed() {
  formRef.value?.resetFields();
}

async function handleDialogConfirm() {
  const valid = await formRef.value?.validate().catch(() => false);
  if (!valid) return;
  submitLoading.value = true;
  try {
    if (dialogVisible.type === "create") {
      await AiMemoryAPI.create({
        memory_type: formData.memory_type,
        category: formData.category || null,
        key: formData.key,
        value: formData.value,
        priority: formData.priority,
        is_active: formData.is_active,
      });
      ElMessage.success(t("ai.common.createSuccess"));
    } else if (editingId.value) {
      await AiMemoryAPI.update(editingId.value, {
        memory_type: formData.memory_type,
        category: formData.category || null,
        key: formData.key,
        value: formData.value,
        priority: formData.priority,
        is_active: formData.is_active,
      });
      ElMessage.success(t("ai.common.updateSuccess"));
    }
    dialogVisible.visible = false;
    loadData();
  } catch {
    /* 错误提示已由全局 HTTP 拦截器统一展示 */
  } finally {
    submitLoading.value = false;
  }
}

async function handleToggleActive(row: AiMemoryItem, val: boolean) {
  if (togglingIds[row.id] || !canUpdate.value) return;
  togglingIds[row.id] = true;
  try {
    await AiMemoryAPI.update(row.id, { is_active: val });
    ElMessage.success(
      val ? t("ai.memoryManage.enabledSuccess") : t("ai.memoryManage.disabledSuccess")
    );
    row.is_active = val;
  } catch {
    /* 错误提示已由全局 HTTP 拦截器统一展示 */
  } finally {
    togglingIds[row.id] = false;
  }
}

loadData();
</script>

<style scoped>
.form-tip {
  margin-left: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
