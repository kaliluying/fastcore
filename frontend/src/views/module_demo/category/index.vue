<template>
  <div class="category-page">
    <div class="category-header">
      <div>
        <h1>{{ t("system.category.title") }}</h1>
        <p>{{ t("system.category.description") }}</p>
      </div>
      <ElButton v-auth="'module_demo:category:create'" type="primary" @click="openCreate">{{
        t("system.category.addCategory")
      }}</ElButton>
    </div>
    <ElCard shadow="never">
      <ElForm class="category-filters" :inline="true" :model="query" @submit.prevent="search">
        <ElFormItem :label="t('system.category.nameLabel')">
          <ElInput
            v-model="query.name"
            :placeholder="t('system.category.namePlaceholder')"
            clearable
            maxlength="64"
            @keyup.enter="search"
          />
        </ElFormItem>
        <ElFormItem :label="t('system.crud.status')">
          <ElSelect
            v-model="query.status"
            :placeholder="t('system.crud.all')"
            clearable
            @clear="query.status = undefined"
          >
            <ElOption :label="t('system.crud.enabled')" :value="0" />
            <ElOption :label="t('system.crud.disabled')" :value="1" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem>
          <ElButton type="primary" :loading="loading" @click="search">{{
            t("system.crud.query")
          }}</ElButton>
          <ElButton @click="resetQuery">{{ t("system.crud.reset") }}</ElButton>
        </ElFormItem>
      </ElForm>
      <FaAsyncState
        v-if="loadError"
        state="error"
        :title="t('system.category.loadFailedTitle')"
        :description="t('system.category.loadFailedDesc')"
      >
        <template #action
          ><ElButton :loading="loading" @click="loadData">{{
            t("system.category.retryLoad")
          }}</ElButton></template
        >
      </FaAsyncState>
      <ElTable
        v-loading="loading"
        :data="rows"
        row-key="id"
        :empty-text="t('system.category.emptyText')"
        @sort-change="changeSort"
      >
        <ElTableColumn
          prop="name"
          :label="t('system.category.nameLabel')"
          min-width="180"
          sortable="custom"
          show-overflow-tooltip
        />
        <ElTableColumn prop="order" :label="t('system.crud.order')" width="100" sortable="custom" />
        <ElTableColumn :label="t('system.crud.status')" width="100">
          <template #default="{ row }"
            ><ElTag :type="row.status === 0 ? 'success' : 'info'">{{
              row.status === 0 ? t("system.crud.enabled") : t("system.crud.disabled")
            }}</ElTag></template
          >
        </ElTableColumn>
        <ElTableColumn
          prop="description"
          :label="t('system.category.noteLabel')"
          min-width="200"
          show-overflow-tooltip
        />
        <ElTableColumn prop="created_time" :label="t('system.crud.createdTime')" min-width="180" />
        <!-- @vue-generic {Category} -->
        <ElTableColumn :label="t('system.crud.operation')" width="150">
          <template #default="{ row }">
            <ElButton
              v-auth="'module_demo:category:update'"
              link
              type="primary"
              :disabled="saving"
              @click="openEdit(row)"
              >{{ t("system.crud.edit") }}</ElButton
            >
            <ElButton
              v-auth="'module_demo:category:delete'"
              link
              type="danger"
              :loading="deletingId === row.id"
              :disabled="deletingId !== null"
              @click="remove(row)"
              >{{ t("system.crud.delete") }}</ElButton
            >
          </template>
        </ElTableColumn>
      </ElTable>
      <ElPagination
        v-model:current-page="query.page_no"
        v-model:page-size="query.page_size"
        :total="total"
        layout="total, prev, pager, next"
        :pager-count="5"
        @current-change="loadData"
      />
    </ElCard>
    <ElDialog
      v-model="dialogVisible"
      append-to-body
      :title="
        editingId === null ? t('system.category.addCategory') : t('system.category.editCategory')
      "
      width="min(92vw, 520px)"
      :close-on-click-modal="false"
      :close-on-press-escape="!saving"
      :show-close="!saving"
    >
      <ElForm
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        :disabled="saving"
        @submit.prevent="save"
      >
        <ElFormItem :label="t('system.category.nameLabel')" prop="name"
          ><ElInput
            v-model="form.name"
            maxlength="64"
            :placeholder="t('system.category.nameExamplePlaceholder')"
        /></ElFormItem>
        <ElFormItem :label="t('system.category.orderLabel')" prop="order"
          ><ElInputNumber v-model="form.order" :min="0" :max="999999"
        /></ElFormItem>
        <ElFormItem :label="t('system.crud.status')"
          ><ElRadioGroup v-model="form.status"
            ><ElRadio :value="0">{{ t("system.crud.enabled") }}</ElRadio
            ><ElRadio :value="1">{{ t("system.crud.disabled") }}</ElRadio></ElRadioGroup
          ></ElFormItem
        >
        <ElFormItem :label="t('system.category.noteLabel')"
          ><ElInput
            v-model="form.description"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
        /></ElFormItem>
      </ElForm>
      <p v-if="saveError" class="category-error" role="alert">{{ saveError }}</p>
      <template #footer
        ><ElButton :disabled="saving" @click="dialogVisible = false">{{
          t("system.crud.cancel")
        }}</ElButton
        ><ElButton type="primary" :loading="saving" @click="save">{{
          t("system.crud.save")
        }}</ElButton></template
      >
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from "element-plus";
import CategoryAPI, {
  type Category,
  type CategoryForm,
  type CategoryQuery,
} from "@/api/module_demo/category";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { t } from "@/locales";

defineOptions({ name: "DemoCategory" });

const query = reactive<CategoryQuery>({ page_no: 1, page_size: 10 });
const rows = ref<Category[]>([]);
const total = ref(0);
const loading = ref(false);
const loadError = ref(false);
const dialogVisible = ref(false);
const editingId = ref<number | null>(null);
const deletingId = ref<number | null>(null);
const saving = ref(false);
const saveError = ref("");
const formRef = ref<FormInstance>();
const form = reactive<CategoryForm>({ name: "", order: 0, status: 0, description: null });
const rules = computed<FormRules>(() => ({
  name: [
    {
      required: true,
      whitespace: true,
      message: t("system.category.nameRequired"),
      trigger: "blur",
    },
  ],
  order: [
    {
      required: true,
      type: "number",
      min: 0,
      max: 999999,
      message: t("system.category.orderRequired"),
      trigger: "blur",
    },
  ],
}));
let loadVersion = 0;

async function loadData(): Promise<void> {
  const version = ++loadVersion;
  loading.value = true;
  loadError.value = false;
  try {
    const response = await CategoryAPI.list({ ...query });
    if (version !== loadVersion) return;
    rows.value = response.data.data.items;
    total.value = response.data.data.total;
  } catch {
    if (version === loadVersion) loadError.value = true;
  } finally {
    if (version === loadVersion) loading.value = false;
  }
}

function search(): void {
  query.page_no = 1;
  void loadData();
}
function resetQuery(): void {
  query.name = undefined;
  query.status = undefined;
  search();
}
function changeSort({ prop, order }: { prop: string | null; order: string | null }): void {
  query.order_by = JSON.stringify(
    prop && order ? [{ [prop]: order === "ascending" ? "asc" : "desc" }] : [{ id: "desc" }]
  );
  search();
}
function openCreate(): void {
  editingId.value = null;
  Object.assign(form, { name: "", order: 0, status: 0, description: null });
  saveError.value = "";
  formRef.value?.clearValidate();
  dialogVisible.value = true;
}
function openEdit(row: Category): void {
  editingId.value = row.id;
  Object.assign(form, {
    name: row.name,
    order: row.order,
    status: row.status,
    description: row.description,
  });
  saveError.value = "";
  formRef.value?.clearValidate();
  dialogVisible.value = true;
}
async function save(): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  saveError.value = "";
  try {
    if (!(await formRef.value?.validate().catch(() => false))) return;
    const data = { ...form, name: form.name.trim(), description: form.description?.trim() || null };
    if (editingId.value === null) await CategoryAPI.create(data);
    else await CategoryAPI.update(editingId.value, data);
    dialogVisible.value = false;
    await loadData();
  } catch {
    saveError.value = t("system.category.saveFailed");
  } finally {
    saving.value = false;
  }
}
async function remove(row: Category): Promise<void> {
  if (deletingId.value !== null) return;
  try {
    await ElMessageBox.confirm(
      t("system.category.deleteConfirmMsg", { name: row.name }),
      t("system.category.deleteConfirmTitle"),
      {
        type: "warning",
        confirmButtonText: t("confirm.confirmBtn"),
        cancelButtonText: t("confirm.cancelBtn"),
      }
    );
  } catch {
    return;
  }
  deletingId.value = row.id;
  try {
    await CategoryAPI.delete([row.id]);
    if (rows.value.length === 1 && (query.page_no || 1) > 1)
      query.page_no = (query.page_no || 1) - 1;
    await loadData();
  } catch {
    ElMessage.error(t("system.category.deleteFailed"));
  } finally {
    deletingId.value = null;
  }
}
onMounted(loadData);
</script>

<style scoped lang="scss">
.category-header {
  display: flex;
  gap: 16px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}

h1 {
  margin: 0;
  font-size: var(--fa-text-page);
  font-weight: 600;
  color: var(--fa-color-text);
}

.category-header p {
  margin: 8px 0 0;
  color: var(--fa-color-text-muted);
}

.category-filters .el-select {
  width: 140px;
}

.el-pagination {
  justify-content: flex-end;
  margin-top: 20px;
}

.category-error {
  color: var(--el-color-danger);
}
@media (width <= 768px) {
  .category-header {
    align-items: flex-start;
  }

  .category-filters {
    display: flex;
    flex-direction: column;
  }

  .category-filters :deep(.el-form-item) {
    margin-right: 0;
  }

  .category-filters :deep(.el-form-item__content) {
    flex: 1;
  }

  .category-filters .el-select {
    width: 100%;
  }

  .category-page :deep(.el-button:not(.is-link)),
  .category-page :deep(.el-input__wrapper),
  .category-page :deep(.el-select__wrapper) {
    min-height: 44px;
  }
}
</style>
