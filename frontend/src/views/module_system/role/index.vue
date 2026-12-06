<!-- 角色管理：Art + useTable；操作列最多 3 个外露 +「更多」 -->
<template>
  <div class="fa-full-height management-page">
    <FaPageHeader :title="t('system.role.title')" :description="t('system.role.description')">
      <template #actions>
        <ElButton
          :aria-expanded="showSearchBar"
          aria-controls="role-filters"
          @click="showSearchBar = !showSearchBar"
        >
          {{ showSearchBar ? t("system.crud.collapseFilters") : t("system.crud.expandFilters") }}
        </ElButton>
        <ElButton :loading="loading" @click="refreshData">{{
          t("system.crud.refreshList")
        }}</ElButton>
      </template>
    </FaPageHeader>
    <div class="fa-management-page">
      <FaSearchBar
        id="role-filters"
        v-show="showSearchBar"
        ref="searchBarRef"
        v-model="searchForm"
        :items="roleSearchItems"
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
        <div class="management-list-heading">
          <h2>{{ t("system.role.listHeading") }}</h2>
          <span role="status">{{
            t("system.role.selectedCount", { count: selectedIds.length })
          }}</span>
        </div>
        <FaTableHeader
          v-model:columns="columnChecks"
          layout="size,fullscreen,columns,rowDrag,settings"
          :loading="loading"
        >
          <template #left>
            <FaTableHeaderLeft
              :remove-ids="selectedIds"
              :perm-create="['module_system:role:create']"
              :perm-export="['module_system:role:export']"
              :perm-delete="['module_system:role:delete']"
              :perm-patch="['module_system:role:patch']"
              :delete-loading="batchDeleting"
              :create-loading="createLoading"
              :more-loading="moreLoading"
              @add="handleAdd"
              @export="openExport"
              @delete="handleBatchDelete"
              @more="handleMoreClick"
            />
          </template>
        </FaTableHeader>

        <FaTable
          ref="faTableRef"
          :loading="loading"
          :error="error"
          :data="data"
          :columns="displayColumns"
          :pagination="pagination"
          :scrollbar-tabindex="0"
          :empty-text="t('system.role.emptyText')"
          @retry="refreshData"
          @selection-change="onTableSelectionChange"
          @pagination:size-change="handleSizeChange"
          @pagination:current-change="handleCurrentChange"
        />
      </ElCard>

      <FaDialog
        v-model="dialogVisible.visible"
        :title="dialogVisible.title"
        width="min(640px, calc(100vw - 24px))"
        dialog-class="crud-embed-dialog"
        modal-class="crud-embed-dialog"
        :form-mode="dialogVisible.type"
        :confirm-loading="submitLoading"
        :form-data="formData"
        :confirm-text="
          dialogVisible.type === 'detail' ? t('system.crud.close') : t('system.role.saveRole')
        "
        @cancel="handleCloseDialog"
        @confirm="dialogVisible.type === 'detail' ? handleCloseDialog() : handleSubmit()"
      >
        <template v-if="dialogVisible.type === 'detail'">
          <FaDescriptions
            :column="isCompact ? 2 : 4"
            :data="detailFormData"
            :items="roleDetailItems"
            max-height="75vh"
          >
            <template #data_scope="{ row }">
              <FaStatusTag
                v-if="row?.data_scope === 1"
                type="primary"
                :label="t('system.role.onlySelfScope')"
              />
              <FaStatusTag
                v-else-if="row?.data_scope === 4"
                type="success"
                :label="t('system.role.allScope')"
              />
            </template>
          </FaDescriptions>
        </template>
        <template v-else>
          <FaForm
            :key="roleFormRenderKey"
            scrollbar
            max-height="75vh"
            ref="dataFormRef"
            v-model="formData"
            :items="roleDialogFormItems"
            :rules="rules"
            label-suffix=":"
            :label-width="100"
            :label-position="isCompact ? 'top' : 'right'"
            :span="24"
            :gutter="16"
            :show-reset="false"
            :show-submit="false"
            class="crud-dialog-art-form management-form"
          >
            <template #status>
              <ElRadioGroup v-model="formData.status">
                <ElRadio :value="0">{{ t("system.crud.enabled") }}</ElRadio>
                <ElRadio :value="1">{{ t("system.crud.disabled") }}</ElRadio>
              </ElRadioGroup>
            </template>
          </FaForm>
        </template>
      </FaDialog>

      <FaPermissonDrawer
        v-if="drawerVisible"
        v-model="drawerVisible"
        :role-name="checkedRole.name"
        :role-id="checkedRole.id"
        @saved="refreshData"
      />

      <FaExportDialog
        v-model="exportVisible"
        :content-config="roleExportContentConfig"
        :query-params="exportQueryParams"
        :page-data="data"
        :selection-data="selectedRows"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
import { useWindowSize } from "@vueuse/core";
import { useTable } from "@/hooks/core/useTable";
import { useImportExport } from "@/hooks/core/useImportExport";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { useCrudForm } from "@/hooks/core/useCrudForm";
import { confirmDelete, confirmBatchDelete, confirmToggleStatus } from "@/hooks/core/useConfirm";
import { cleanEmptyArrayParams, stripPaginationParams } from "@/utils/query";
import { renderTableOperationCell, type TableOperationAction, resolveStatusColumns } from "@utils";
import type { ColumnOption } from "@/types/component";
import RoleAPI, {
  type RoleForm,
  type RoleTable,
  type TableExportQuery,
} from "@/api/module_system/role";
import { useAuth } from "@/hooks/core/useAuth";
import { useUserStore } from "@stores";
import type { IObject } from "@/components/modal/types";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { DescriptionsItem } from "@/components/others/fa-descriptions/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type FaForm from "@/components/forms/fa-form/index.vue";
import { ElMessage } from "element-plus";
import FaPermissonDrawer from "./components/FaPermissonDrawer.vue";
import { t } from "@/locales";

defineOptions({
  name: "Role",
  inheritAttrs: false,
});

const { hasAuth } = useAuth();
const { width } = useWindowSize();
const isCompact = computed(() => width.value <= 640);

type RoleSearchForm = {
  name?: string;
  status?: number;
  created_time?: string[];
};

function normalizeRoleQuery(params: Record<string, unknown>): TableExportQuery {
  const p = cleanEmptyArrayParams({ ...params });
  return p as TableExportQuery;
}

function buildRoleReplaceParams(p: RoleSearchForm): Record<string, unknown> {
  return {
    name: p.name,
    status: p.status,
    created_time:
      Array.isArray(p.created_time) && p.created_time.length === 2 ? p.created_time : undefined,
  };
}

function buildRoleRowActions(
  row: RoleTable,
  ctx: {
    onPerm: (id: number, name: string) => void;
    onDetail: (id: number) => void;
    onEdit: (id: number) => void;
    onDelete: (id: number) => void;
  }
): TableOperationAction[] {
  const isSys = row.id === 1;
  const warnSys = () => ElMessage.warning(t("system.role.sysDefaultWarn"));

  const all: TableOperationAction[] = [
    {
      key: "perm",
      label: t("system.role.assignPerm"),
      artType: "view",
      icon: "ri:shield-keyhole-line",
      iconColor: "var(--el-color-primary)",
      perm: "module_system:role:permission",
      disabled: isSys,
      run: () => {
        if (isSys) {
          warnSys();
          return;
        }
        ctx.onPerm(row.id!, row.name);
      },
    },
    {
      key: "detail",
      label: t("system.crud.detail"),
      artType: "view",
      perm: "module_system:role:detail",
      run: () => ctx.onDetail(row.id!),
    },
    {
      key: "edit",
      label: t("system.crud.edit"),
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "module_system:role:update",
      disabled: isSys,
      run: () => {
        if (isSys) {
          warnSys();
          return;
        }
        ctx.onEdit(row.id!);
      },
    },
    {
      key: "delete",
      label: t("system.crud.delete"),
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_system:role:delete",
      disabled: isSys,
      run: () => {
        if (isSys) {
          warnSys();
          return;
        }
        ctx.onDelete(row.id!);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatRoleOperationCell(row: RoleTable, ctx: Parameters<typeof buildRoleRowActions>[1]) {
  return renderTableOperationCell(buildRoleRowActions(row, ctx), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 role-table-actions",
  });
}

const searchForm = ref<RoleSearchForm>({
  name: undefined,
  status: undefined,
  created_time: undefined,
});

const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const statusOptions = computed(() => [
  { label: t("system.crud.enabled"), value: "true" },
  { label: t("system.crud.disabled"), value: "false" },
]);

const roleSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: t("system.role.roleName"),
    key: "name",
    type: "input",
    placeholder: t("system.role.roleNamePlaceholder"),
    clearable: true,
    span: 6,
  },
  {
    label: t("system.crud.status"),
    key: "status",
    type: "select",
    props: {
      placeholder: t("system.crud.selectStatusPlaceholder"),
      options: statusOptions.value,
      clearable: true,
    },
    span: 6,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);

// ─── 表格多选 ───
const { selectedRows, selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<RoleTable>();

const createLoading = ref(false);
const moreLoading = ref(false);

const drawerVisible = ref(false);
const checkedRole = ref({ id: 0, name: "" });

function handleOpenAssignPermDialog(roleId: number, roleName: string) {
  checkedRole.value = { id: roleId, name: roleName };
  drawerVisible.value = true;
}

async function deleteRoleRow(id: number) {
  try {
    await confirmDelete();
    await RoleAPI.deleteRole([id]);
    const userStore = useUserStore();
    await userStore.getUserInfo();
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  }
}

// ─── 对话框状态 ───
const { dialogVisible } = useCrudDialog();

const detailFormData = ref<RoleTable>({} as RoleTable);

const roleDetailItems = computed<DescriptionsItem[]>(() => [
  { label: t("system.role.roleName"), prop: "name" },
  { label: t("system.crud.order"), prop: "order" },
  { label: t("system.role.roleCode"), prop: "code" },
  { label: t("system.role.dataScope"), prop: "data_scope", slot: "data_scope" },
  {
    label: t("system.crud.status"),
    prop: "status",
    tag: {
      map: {
        "0": { type: "success", text: t("system.crud.enabled") },
        "1": { type: "danger", text: t("system.crud.disabled") },
      },
    },
  },
  { label: t("system.crud.createdTime"), prop: "created_time" },
  { label: t("system.crud.updatedTime"), prop: "updated_time" },
  { label: t("system.crud.description"), prop: "description", span: 4 },
]);

const formData = ref<RoleForm>({
  id: undefined,
  name: undefined,
  order: 1,
  code: "",
  status: 0,
  description: undefined,
});

const CODE_PATTERN = /^[A-Za-z][A-Za-z0-9_]{1,15}$/;

const rules = computed(() => ({
  name: [{ required: true, message: t("system.role.nameRequired"), trigger: "blur" }],
  code: [
    { required: true, message: t("system.role.codeRequired"), trigger: "blur" },
    {
      pattern: CODE_PATTERN,
      message: t("system.role.codePatternMsg"),
      trigger: "blur",
    },
  ],
  order: [{ required: true, message: t("system.role.orderRequired"), trigger: "blur" }],
  status: [{ required: true, message: t("system.role.statusRequired"), trigger: "blur" }],
}));

const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const roleFormRenderKey = ref(0);

const initialFormData: RoleForm = {
  id: undefined,
  name: undefined,
  order: 1,
  code: "",
  status: 0,
  description: undefined,
};

// ─── CRUD 表单 ───
const { submitLoading, handleCloseDialog, handleOpenDialog, handleSubmit } = useCrudForm<RoleForm>({
  formData,
  initialFormData,
  dialogVisible,
  dataFormRef,
  formRenderKey: roleFormRenderKey,
  detailApi: RoleAPI.detailRole,
  createApi: RoleAPI.createRole,
  updateApi: RoleAPI.updateRole,
  titles: () => ({
    create: t("system.role.createTitle"),
    update: t("system.role.updateTitle"),
    detail: t("system.role.detailTitle"),
  }),
  detailFormData,
  onCreateSuccess: async () => {
    await refreshCreate();
  },
  onUpdateSuccess: async () => {
    await refreshUpdate();
  },
  onSubmitSuccess: async () => {
    const userStore = useUserStore();
    await userStore.getUserInfo();
  },
});

async function handleAdd() {
  createLoading.value = true;
  try {
    await handleOpenDialog("create");
  } finally {
    createLoading.value = false;
  }
}

const opCtx = {
  onPerm: handleOpenAssignPermDialog,
  onDetail: (id: number) => void handleOpenDialog("detail", id),
  onEdit: (id: number) => void handleOpenDialog("update", id),
  onDelete: deleteRoleRow,
};

const roleDialogFormItems = computed<FormItem[]>(() => [
  {
    label: t("system.role.roleName"),
    key: "name",
    type: "input",
    span: 24,
    props: { placeholder: t("system.role.roleNamePlaceholder") },
  },
  {
    label: t("system.crud.order"),
    key: "order",
    type: "number",
    span: 24,
    props: {
      controlsPosition: "right",
      min: 0,
      style: { width: "100px" },
    },
  },
  {
    label: t("system.role.roleCode"),
    key: "code",
    type: "input",
    span: 24,
    props: {
      placeholder: t("system.role.roleCodePlaceholder"),
      maxlength: 16,
      showWordLimit: true,
    },
  },
  {
    label: t("system.crud.status"),
    key: "status",
    type: "input",
    span: 24,
    placeholder: "",
  },
  {
    label: t("system.crud.description"),
    key: "description",
    type: "input",
    span: 24,
    props: {
      type: "textarea",
      rows: 4,
      maxlength: 100,
      showWordLimit: true,
      placeholder: t("system.role.descPlaceholder"),
    },
  },
]);

const {
  columns,
  columnChecks,
  data,
  loading,
  error,
  pagination,
  searchParams,
  getData,
  replaceSearchParams,
  resetSearchParams,
  handleSizeChange,
  handleCurrentChange,
  refreshData,
  refreshCreate,
  refreshUpdate,
  refreshRemove,
} = useTable({
  core: {
    apiFn: RoleAPI.listRole,
    apiParams: {
      page_no: 1,
      page_size: 10,
    },
    columnsFactory: resolveStatusColumns<RoleTable>(() => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: t("system.crud.index") },
      { prop: "name", label: t("system.role.roleName"), minWidth: 100, showOverflowTooltip: true },
      { prop: "code", label: t("system.role.roleCode"), minWidth: 100, showOverflowTooltip: true },
      {
        prop: "data_scope",
        label: t("system.role.dataScope"),
        minWidth: 200,
        status: {
          1: { type: "primary", text: t("system.role.onlySelfScope") },
          4: { type: "success", text: t("system.role.allScope") },
        },
      },
      { prop: "order", label: t("system.crud.order"), width: 80, showOverflowTooltip: true },
      {
        prop: "status",
        label: t("system.crud.status"),
        width: 88,
        status: {
          0: { type: "success", text: t("system.crud.enabled") },
          1: { type: "danger", text: t("system.crud.disabled") },
        },
      },
      {
        prop: "description",
        label: t("system.crud.description"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      {
        prop: "created_time",
        label: t("system.crud.createdTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "updated_time",
        label: t("system.crud.updatedTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "operation",
        label: t("system.crud.operation"),
        width: 220,
        fixed: "right",
        align: "right",
        formatter: (row: RoleTable) => formatRoleOperationCell(row, opCtx),
      },
    ]),
  },
});

const displayColumns = computed(() =>
  isCompact.value
    ? (columns?.value?.map((column: ColumnOption<RoleTable>) => ({
        ...column,
        fixed: undefined,
      })) ?? [])
    : (columns?.value ?? [])
);

const roleCrudCols = computed(
  () =>
    columns?.value?.map((c: ColumnOption<RoleTable>) => {
      const t = (c as { type?: string }).type;
      return {
        prop: c.prop,
        label: c.label,
        type: t === "selection" ? ("selection" as const) : ("default" as const),
        show: true,
      };
    }) ?? []
);

const exportQueryParams = computed(() => {
  const sp = stripPaginationParams(searchParams as Record<string, unknown>);
  return normalizeRoleQuery(sp);
});

const roleExportContentConfig = computed(() => ({
  permPrefix: "module_system:role",
  cols: roleCrudCols.value,
  exportsBlobAction: async (params: IObject) => {
    const base = { ...exportQueryParams.value };
    const merged = normalizeRoleQuery({ ...base, ...params } as Record<string, unknown>);
    const res = await RoleAPI.exportRole(merged);
    return res.data as Blob;
  },
}));

const { exportVisible, openExport } = useImportExport();

async function handleSearchBarSearch(params: RoleSearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams(buildRoleReplaceParams(params));
  getData();
}

function onResetSearch() {
  searchForm.value = {
    name: undefined,
    status: undefined,
    created_time: undefined,
  };
  void resetSearchParams();
}

async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (ids.length === 0) return;
  try {
    await confirmBatchDelete(ids.length);
    batchDeleting.value = true;
    await RoleAPI.deleteRole(ids);
    const userStore = useUserStore();
    await userStore.getUserInfo();
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  } finally {
    batchDeleting.value = false;
  }
}

async function handleMoreClick(status: number) {
  const ids = selectedIds.value;
  if (!ids.length) {
    ElMessage.warning(t("system.crud.selectFirstWarn"));
    return;
  }
  try {
    await confirmToggleStatus(status);
    moreLoading.value = true;
    await RoleAPI.batchRole({ ids, status });
    await refreshData();
    const userStore = useUserStore();
    await userStore.getUserInfo();
  } catch {
    // 用户取消
  } finally {
    moreLoading.value = false;
  }
}
</script>

<style scoped lang="scss">
.management-page {
  min-width: 0;

  :deep(.data-table__toolbar--left .el-space) {
    flex-wrap: wrap;
  }

  :deep(.data-table__toolbar--left .el-button--primary.is-plain) {
    --el-button-text-color: var(--el-color-white);
    --el-button-bg-color: var(--el-color-primary);
    --el-button-hover-text-color: var(--el-color-white);
    --el-button-hover-bg-color: var(--el-color-primary-dark-2);
  }

  :deep(.data-table__toolbar--left .el-button--success),
  :deep(.data-table__toolbar--left .el-button--warning) {
    --el-button-text-color: var(--fa-color-text);
    --el-button-bg-color: var(--fa-color-surface);
    --el-button-border-color: var(--fa-color-border);
  }

  :deep(button:focus-visible) {
    outline: 2px solid var(--el-color-primary);
    outline-offset: 2px;
  }
}

.management-list-heading {
  display: flex;
  flex-wrap: wrap;
  gap: var(--fa-space-2);
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--fa-space-4);

  h2 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--fa-color-text);
  }

  span {
    font-size: 13px;
    color: var(--fa-color-text-muted);
  }
}

@media (width <= 640px) {
  .management-page {
    :deep(.el-button + .el-button) {
      margin-left: 0;
    }
  }

  .management-form :deep(.el-radio),
  .management-form :deep(.el-checkbox) {
    min-height: 44px;
  }
}
</style>
