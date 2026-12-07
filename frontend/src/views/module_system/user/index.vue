<!-- 用户管理 -->
<template>
  <div class="fa-full-height user-manage-page management-page">
    <FaPageHeader :title="t('system.user.title')" :description="t('system.user.description')">
      <template #actions>
        <ElButton
          :aria-expanded="showSearchBar"
          aria-controls="user-filters"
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
        id="user-filters"
        v-show="showSearchBar"
        ref="searchBarRef"
        v-model="searchForm"
        :items="userSearchItems"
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
          <h2>{{ t("system.user.listHeading") }}</h2>
          <span role="status">{{
            t("system.user.selectedCount", { count: selectedIds.length })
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
              :perm-create="['module_system:user:create']"
              :perm-import="['module_system:user:import']"
              :perm-export="['module_system:user:export']"
              :perm-delete="['module_system:user:delete']"
              :perm-patch="['module_system:user:patch']"
              :import-loading="uploadLoading"
              :delete-loading="batchDeleting"
              :create-loading="createLoading"
              :more-loading="moreLoading"
              @add="handleAdd"
              @import="openImport"
              @export="openExport"
              @delete="handleBatchDelete"
              @more="handleMoreClick"
            />
          </template>
        </FaTableHeader>

        <FaTable
          ref="faTableRef"
          row-key="id"
          :loading="loading"
          :error="error"
          :data="data"
          :columns="displayColumns"
          :pagination="pagination"
          :scrollbar-tabindex="0"
          :empty-text="t('system.user.emptyText')"
          @retry="refreshData"
          @selection-change="onTableSelectionChange"
          @pagination:size-change="handleSizeChange"
          @pagination:current-change="handleCurrentChange"
        />
      </ElCard>
      <FaDrawer
        v-model="dialogVisible.visible"
        :title="dialogVisible.title"
        append-to-body
        :size="drawerSize"
        :form-mode="dialogVisible.type"
        :confirm-loading="submitLoading"
        :form-data="formData"
        :confirm-text="
          dialogVisible.type === 'detail' ? t('system.crud.close') : t('system.user.saveUser')
        "
        @cancel="handleCloseDialog"
        @confirm="dialogVisible.type === 'detail' ? handleCloseDialog() : handleSubmit()"
      >
        <template v-if="dialogVisible.type === 'detail'">
          <FaDescriptions
            :column="2"
            :data="detailFormData"
            :items="userDetailItems"
            :scrollbar="false"
          >
            <!-- 头像 → 自定义渲染 -->
            <template #avatar="{ row }">
              <ElAvatar v-if="row?.avatar" :src="row?.avatar as string" size="small" />
              <ElAvatar v-else :icon="UserFilled" size="small" />
            </template>
            <!-- 性别 → 三种状态 Tag -->
            <template #gender="{ row }">
              <FaStatusTag
                v-if="row?.gender === '0'"
                type="success"
                :label="t('system.crud.male')"
              />
              <FaStatusTag
                v-else-if="row?.gender === '1'"
                type="warning"
                :label="t('system.crud.female')"
              />
              <FaStatusTag v-else type="info" :label="t('system.crud.unknown')" />
            </template>
            <!-- 角色 → 数组 join 渲染 -->
            <template #roles="{ row }">
              {{ (row as UserInfo | null)?.roles?.map((item) => item.name).join("、") ?? "" }}
            </template>
          </FaDescriptions>
        </template>
        <template v-else>
          <FaForm
            :key="userFormRenderKey"
            ref="dataFormRef"
            v-model="formData"
            :items="userDialogFormItems"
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
            <template #role_ids>
              <ElSelect
                v-model="formData.role_ids"
                multiple
                :placeholder="t('system.user.selectRolesPlaceholder')"
              >
                <ElOption
                  v-for="item in roleOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                  :disabled="item.disabled"
                />
              </ElSelect>
            </template>
          </FaForm>
        </template>
      </FaDrawer>

      <ElAlert
        v-if="importResult"
        class="mb-4"
        :title="
          t('system.user.importResultTitle', {
            success: importResult.success_count,
            failed: importResult.failed_count,
          })
        "
        :type="importResultType"
        :closable="false"
        show-icon
        role="status"
      >
        <ul class="max-h-40 overflow-y-auto">
          <li v-for="error in importResult.errors" :key="error.row">
            {{ t("system.user.importRowError", { row: error.row, message: error.message }) }}
          </li>
          <li v-for="item in importResult.created_passwords || []" :key="item.username">
            {{
              t("system.user.importTempPassword", {
                username: item.username,
                password: item.password,
              })
            }}
          </li>
        </ul>
      </ElAlert>

      <FaImportDialog
        v-model="importVisible"
        :content-config="userImportContentConfig"
        default-template-file-name="user_import_template.xlsx"
        :loading="uploadLoading"
        @upload="handleImportUpload"
      />

      <FaExportDialog
        v-model="exportVisible"
        :content-config="userExportContentConfig"
        :query-params="exportQueryParams"
        :page-data="data"
        :selection-data="selectedRows"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
defineOptions({
  name: "User",
  inheritAttrs: false,
});

import { h } from "vue";
import { useWindowSize } from "@vueuse/core";
import { UserFilled } from "@element-plus/icons-vue";
import { ElAvatar } from "element-plus";
import { DeviceEnum } from "@/enums/settings/device.enum";
import { ResultEnum } from "@/enums/api/result.enum";
import { useTable } from "@/hooks/core/useTable";
import { useImportExport } from "@/hooks/core/useImportExport";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { confirmDelete, confirmBatchDelete, confirmToggleStatus } from "@/hooks/core/useConfirm";
import { cleanEmptyArrayParams, stripPaginationParams } from "@/utils/query";
import UserAPI, {
  type UserForm,
  type UserInfo,
  type UserExportQuery,
  type UserImportResult,
} from "@/api/module_system/user";
import { renderTableOperationCell, type TableOperationAction, resolveStatusColumns } from "@utils";
import RoleAPI from "@/api/module_system/role";
import { useAppStore, useUserStore } from "@stores";
import { useAuth } from "@/hooks/core/useAuth";
import type { ColumnOption } from "@/types/component";
import type { DescriptionsItem } from "@/components/others/fa-descriptions/index.vue";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type FaForm from "@/components/forms/fa-form/index.vue";
import type { IContentConfig, IObject } from "@/components/modal/types";
import { ElMessage, ElMessageBox } from "element-plus";
import { t } from "@/locales";

const { hasAuth } = useAuth();
const appStore = useAppStore();
const userStore = useUserStore();
const { width } = useWindowSize();
const isCompact = computed(() => width.value <= 640);

type UserSearchForm = {
  username?: string;
  name?: string;
  status?: number;
  created_id?: number;
  created_time?: string[];
};

function buildUserReplaceParams(u: UserSearchForm): Record<string, unknown> {
  return {
    username: u.username,
    name: u.name,
    status: u.status,
    created_id: u.created_id,
    created_time:
      Array.isArray(u.created_time) && u.created_time.length === 2 ? u.created_time : undefined,
  };
}

function fetchUserTableList(params: Record<string, unknown>) {
  return UserAPI.listUser({ page_no: 1, page_size: 10, ...params });
}

function buildUserRowActions(
  row: UserInfo,
  ctx: {
    onResetPwd: (row: UserInfo) => void;
    onDetail: (id: number) => void;
    onEdit: (id: number) => void;
    onDelete: (id: number) => void;
  }
): TableOperationAction[] {
  const sys = row.is_superuser === true;
  const all: TableOperationAction[] = [
    {
      key: "resetPwd",
      label: t("system.user.resetPwdAction"),
      artType: "edit",
      icon: "ri:refresh-line",
      perm: "module_system:user:update",
      disabled: sys,
      run: () => {
        if (sys) return;
        ctx.onResetPwd(row);
      },
    },
    {
      key: "detail",
      label: t("system.crud.detail"),
      artType: "view",
      perm: "module_system:user:detail",
      run: () => ctx.onDetail(row.id!),
    },
    {
      key: "edit",
      label: t("system.crud.edit"),
      artType: "edit",
      perm: "module_system:user:update",
      disabled: sys,
      run: () => {
        if (sys) return;
        ctx.onEdit(row.id!);
      },
    },
    {
      key: "delete",
      label: t("system.crud.delete"),
      artType: "delete",
      perm: "module_system:user:delete",
      disabled: sys,
      run: () => {
        if (sys) return;
        ctx.onDelete(row.id!);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatUserOperationCell(row: UserInfo, ctx: Parameters<typeof buildUserRowActions>[1]) {
  const actions = buildUserRowActions(row, ctx);
  return renderTableOperationCell(actions, {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 user-table-actions",
  });
}

const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const userFormRenderKey = ref(0);
const submitLoading = ref(false);
const uploadLoading = ref(false);
const importResult = ref<UserImportResult | null>(null);
const importResultType = computed(() => {
  if (!importResult.value?.failed_count) return "success";
  return importResult.value.success_count ? "warning" : "error";
});
const createLoading = ref(false);
const moreLoading = ref(false);

const drawerSize = computed(() =>
  appStore.device === DeviceEnum.DESKTOP ? "min(450px, calc(100vw - 24px))" : "calc(100vw - 24px)"
);
const roleOptions = ref<Array<{ value: number; label: string; disabled?: boolean }>>();
const { importVisible, exportVisible, openImport, openExport } = useImportExport();
const detailFormData = ref<UserInfo>({});

// 用户详情描述项配置 —— 数据驱动 + 关键字段用具名插槽覆盖
const userDetailItems = computed<DescriptionsItem[]>(() => {
  const items: DescriptionsItem[] = [
    { label: t("system.user.idCol"), prop: "id" },
    { label: t("system.user.avatarCol"), prop: "avatar", slot: "avatar" }, // 自定义插槽渲染
    { label: t("system.user.username"), prop: "username" },
    { label: t("system.user.nickname"), prop: "name" },
    { label: t("system.crud.gender"), prop: "gender", slot: "gender" }, // 三种状态 Tag
    { label: t("system.user.rolesCol"), prop: "roles", slot: "roles" }, // 数组 join 渲染
    { label: t("system.user.email"), prop: "email" },
    { label: t("system.user.mobile"), prop: "mobile" },
    {
      label: t("system.user.isSuperuser"),
      prop: "is_superuser",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "info", text: t("system.crud.no") },
        },
      },
    },
    {
      label: t("system.crud.status"),
      prop: "status",
      tag: {
        map: {
          0: { type: "success", text: t("system.crud.enabled") },
          1: { type: "danger", text: t("system.crud.disabled") },
        },
      },
    },
    { label: t("system.user.lastLogin"), prop: "last_login" },
    { label: t("system.crud.createdBy"), prop: "created_by.name" },
    { label: t("system.crud.updatedBy"), prop: "updated_by.name" },
    { label: t("system.crud.createdTime"), prop: "created_time" },
    { label: t("system.crud.updatedTime"), prop: "updated_time" },
    { label: t("system.crud.description"), prop: "description", span: 4 },
  ];
  return items;
});

// 用户新增/编辑表单配置 —— 角色多选字段使用插槽渲染
const userDialogFormItems = computed<FormItem[]>(() => [
  {
    key: "username",
    label: t("system.user.username"),
    type: "input",
    props: { placeholder: t("system.user.usernamePlaceholder"), disabled: !!formData.value.id },
  },
  {
    key: "name",
    label: t("system.user.nickname"),
    type: "input",
    props: { placeholder: t("system.user.nicknamePlaceholder") },
  },
  {
    key: "gender",
    label: t("system.crud.gender"),
    type: "select",
    props: {
      placeholder: t("system.user.genderPlaceholder"),
      options: [
        { label: t("system.crud.male"), value: "0" },
        { label: t("system.crud.female"), value: "1" },
        { label: t("system.crud.unknown"), value: "2" },
      ],
    },
  },
  {
    key: "mobile",
    label: t("system.user.mobile"),
    type: "input",
    props: { placeholder: t("system.user.mobilePlaceholder"), maxlength: 11 },
  },
  {
    key: "email",
    label: t("system.user.email"),
    type: "input",
    props: { placeholder: t("system.user.emailPlaceholder"), maxlength: 50 },
  },
  {
    key: "role_ids",
    label: t("system.user.rolesCol"),
    type: "input" /* 实际渲染由 #role_ids 插槽接管 */,
  },
  {
    key: "password",
    label: t("system.user.password"),
    type: "input",
    hidden: !!formData.value.id,
    props: {
      placeholder: t("system.user.passwordPlaceholder"),
      type: "password",
      showPassword: true,
      clearable: true,
    },
  },
  { key: "is_superuser", label: t("system.user.isSuperuser"), type: "switch" },
  {
    key: "status",
    label: t("system.crud.status"),
    type: "radiogroup",
    props: {
      options: [
        { label: t("system.crud.enabled"), value: 0 },
        { label: t("system.crud.disabled"), value: 1 },
      ],
    },
  },
  {
    key: "description",
    label: t("system.crud.description"),
    type: "input",
    props: {
      type: "textarea",
      rows: 4,
      maxlength: 100,
      showWordLimit: true,
      placeholder: t("system.user.descPlaceholder"),
    },
  },
]);

const searchForm = ref<UserSearchForm>({
  username: undefined,
  name: undefined,
  status: undefined,
  created_id: undefined,
  created_time: undefined,
});

const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const statusOptions = computed(() => [
  { label: t("system.crud.enabled"), value: 0 },
  { label: t("system.crud.disabled"), value: 1 },
]);

const userSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: t("system.user.username"),
    key: "username",
    type: "input",
    placeholder: t("system.user.usernamePlaceholder"),
    clearable: true,
    span: 6,
  },
  {
    label: t("system.user.nickname"),
    key: "name",
    type: "input",
    placeholder: t("system.user.nicknamePlaceholder"),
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
const { selectedRows, selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<UserInfo>();

async function handleResetPassword(row: UserInfo) {
  try {
    const { value } = await ElMessageBox.prompt(
      t("system.user.resetPwdPrompt", { username: row.username ?? "" }),
      t("system.user.resetPwdTitle"),
      { confirmButtonText: t("confirm.confirmBtn"), cancelButtonText: t("confirm.cancelBtn") }
    );
    if (!value || value.length < 6) {
      ElMessage.warning(t("system.user.passwordMinWarn"));
      return;
    }
    await UserAPI.resetUserPassword(row.id!, { password: value });
  } catch {
    // 用户取消
  }
}

async function deleteUserRow(id: number) {
  try {
    await confirmDelete();
    await UserAPI.deleteUser([id]);
    const idSet = [id];
    if (userStore.basicInfo.id && idSet.includes(userStore.basicInfo.id)) {
      userStore.clearUserInfo();
    } else {
      ElMessage.success(t("system.user.deleteSuccess"));
    }
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  }
}

const opCtx = {
  onResetPwd: handleResetPassword,
  onDetail: (id: number) => void handleOpenDialog("detail", id),
  onEdit: (id: number) => void handleOpenDialog("update", id),
  onDelete: deleteUserRow,
};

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
    apiFn: fetchUserTableList,
    apiParams: {
      page_no: 1,
      page_size: 20,
    },
    columnsFactory: resolveStatusColumns<UserInfo>(() => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: t("system.crud.index") },
      {
        prop: "avatar",
        label: t("system.user.avatarCol"),
        width: 72,
        align: "center",
        formatter: (row: UserInfo) =>
          h(
            ElAvatar,
            {
              size: 28,
              src: row.avatar || undefined,
            },
            () => (!row.avatar ? h(UserFilled) : undefined)
          ),
      },
      {
        prop: "username",
        label: t("system.user.username"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      { prop: "name", label: t("system.user.nickname"), minWidth: 100, showOverflowTooltip: true },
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
        prop: "gender",
        label: t("system.crud.gender"),
        width: 88,
        status: {
          "0": { type: "success", text: t("system.crud.male") },
          "1": { type: "warning", text: t("system.crud.female") },
          "2": { type: "info", text: t("system.crud.unknown") },
        },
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
        width: 280,
        fixed: "right",
        align: "right",
        formatter: (row: UserInfo) => formatUserOperationCell(row, opCtx),
      },
    ]),
  },
});

const displayColumns = computed(() =>
  isCompact.value
    ? (columns?.value?.map((column: ColumnOption<UserInfo>) => ({ ...column, fixed: undefined })) ??
      [])
    : (columns?.value ?? [])
);

const userCrudCols = computed(
  () =>
    columns?.value?.map((c: ColumnOption<UserInfo>) => {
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
  const q = cleanEmptyArrayParams(sp) as Record<string, unknown>;
  if (typeof q.status === "string") {
    const s = q.status;
    if (s === "true" || s === "false") {
      q.status = s === "true";
    }
  }
  return q;
});

const userImportContentConfig = computed<IContentConfig>(() => ({
  permPrefix: "module_system:user",
  cols: userCrudCols.value,
  indexAction: async () => ({}),
  importTemplate: () => UserAPI.downloadTemplateUser(),
}));

const userExportContentConfig = computed(() => ({
  permPrefix: "module_system:user",
  cols: userCrudCols.value,
  exportsBlobAction: async (params: IObject) => {
    const merged = cleanEmptyArrayParams({
      ...(exportQueryParams.value as Record<string, unknown>),
      ...params,
    } as Record<string, unknown>) as Record<string, unknown>;
    if (typeof merged.status === "string") {
      const s = merged.status;
      if (s === "true" || s === "false") {
        merged.status = s === "true";
      }
    }
    const res = await UserAPI.exportUser(merged as UserExportQuery);
    return res.data as Blob;
  },
}));

const formData = ref<UserForm>({
  id: undefined,
  username: undefined,
  name: undefined,
  role_ids: undefined,
  role_names: undefined,
  password: undefined,
  gender: undefined,
  email: undefined,
  mobile: undefined,
  is_superuser: false,
  status: 0,
  description: undefined,
});

const { dialogVisible } = useCrudDialog();

const rules = computed(() => ({
  username: [{ required: true, message: t("system.user.usernameRequired"), trigger: "blur" }],
  name: [{ required: true, message: t("system.user.nameRequired"), trigger: "blur" }],
  password: [{ required: true, message: t("system.user.passwordRequired"), trigger: "blur" }],
  gender: [{ required: false, message: t("system.user.genderRequired"), trigger: "blur" }],
  email: [
    {
      pattern: /\w[-\w.+]*@([A-Za-z0-9][-A-Za-z0-9]+\.)+[A-Za-z]{2,14}/,
      message: t("system.user.emailInvalid"),
      trigger: "blur",
    },
  ],
  mobile: [
    {
      pattern: /^1[3|4|5|6|7|8|9][0-9]\d{8}$/,
      message: t("system.user.mobileInvalid"),
      trigger: "blur",
    },
  ],
  is_superuser: [
    { required: true, message: t("system.user.isSuperuserRequired"), trigger: "blur" },
  ],
  status: [{ required: true, message: t("system.user.statusRequired"), trigger: "blur" }],
}));

const initialFormData: UserForm = {
  id: undefined,
  username: undefined,
  name: undefined,
  role_ids: undefined,
  role_names: undefined,
  password: undefined,
  gender: undefined,
  email: undefined,
  mobile: undefined,
  is_superuser: false,
  status: 0,
  description: undefined,
};

async function handleSearchBarSearch(params: UserSearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams(buildUserReplaceParams(params));
  await getData();
}

function onResetSearch() {
  searchForm.value = {
    username: undefined,
    name: undefined,
    status: undefined,
    created_id: undefined,
    created_time: undefined,
  };
  void resetSearchParams();
}

async function handleImportUpload(formDataUpload: FormData) {
  uploadLoading.value = true;
  importResult.value = null;
  try {
    const response = await UserAPI.importUser(formDataUpload);
    if (response.data.code === ResultEnum.SUCCESS) {
      const result = response.data.data;
      if (typeof result === "string") {
        ElMessage.success(`${response.data.msg}，${result}`);
        importVisible.value = false;
        await refreshData();
        return;
      }
      importResult.value = result;
      const message = t("system.user.importResultTitle", {
        success: result.success_count,
        failed: result.failed_count,
      });
      if (!result.failed_count) {
        ElMessage.success(message);
        importVisible.value = false;
      } else if (result.success_count) {
        ElMessage.warning(message);
      } else {
        ElMessage.error(message);
      }
      if (result.success_count) await refreshData();
    } else {
      ElMessage.error(response.data.msg || t("system.user.importFailed"));
    }
  } catch (error: unknown) {
    console.error(error);
    ElMessage.error(t("system.user.uploadFailed"));
  } finally {
    uploadLoading.value = false;
  }
}

async function resetForm() {
  if (dataFormRef.value) {
    dataFormRef.value.resetFields();
    dataFormRef.value.clearValidate();
  }
  Object.assign(formData.value, initialFormData);
}

async function handleCloseDialog() {
  dialogVisible.visible = false;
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

async function loadRoles() {
  const roleResponse = await RoleAPI.listRole();
  const roleRows = roleResponse.data.data?.items ?? [];
  roleOptions.value = roleRows
    .filter((item) => item.id !== undefined && item.name !== undefined)
    .map((item) => ({
      value: item.id as number,
      label: item.name as string,
      disabled: item.status === 1,
    }));
}

async function handleOpenDialog(type: "create" | "update" | "detail", id?: number) {
  dialogVisible.type = type;
  if (type === "detail") {
    if (id) {
      const response = await UserAPI.detailUser(id);
      dialogVisible.title = t("system.user.detailTitle");
      Object.assign(detailFormData.value, response.data.data ?? {});
    }
  } else {
    const [userRes] = await Promise.all([
      id ? UserAPI.detailUser(id) : Promise.resolve(null),
      loadRoles(),
    ]);

    if (id && userRes) {
      dialogVisible.title = t("system.user.updateTitle");
      Object.assign(formData.value, userRes.data.data);
      formData.value.role_ids = (userRes.data.data.roles || [])
        .map((item) => item.id)
        .filter((id): id is number => id !== undefined);
    } else {
      dialogVisible.title = t("system.user.createTitle");
      Object.assign(formData.value, initialFormData);
      formData.value.id = undefined;
      userFormRenderKey.value += 1;
    }
  }
  dialogVisible.visible = true;
  await nextTick();
  if (dataFormRef.value) {
    dataFormRef.value.clearValidate();
  }
}

async function handleSubmit() {
  const form = dataFormRef.value;
  if (!form) return;
  const valid = await Promise.resolve(form.validate()).catch(() => false);
  if (!valid) return;
  submitLoading.value = true;
  const id = formData.value.id;
  try {
    if (id) {
      await UserAPI.updateUser(id, formData.value);
      await refreshUpdate();
    } else {
      await UserAPI.createUser(formData.value);
      await refreshCreate();
    }
    dialogVisible.visible = false;
    await resetForm();
    if (id === userStore.basicInfo.id) {
      await userStore.getUserInfo();
    }
  } catch (error: unknown) {
    console.error(error);
  } finally {
    submitLoading.value = false;
  }
}

async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (ids.length === 0) return;
  try {
    await confirmBatchDelete(ids.length);
    batchDeleting.value = true;
    await UserAPI.deleteUser(ids);
    if (userStore.basicInfo.id && ids.includes(userStore.basicInfo.id)) {
      userStore.clearUserInfo();
    } else {
      console.info(`删除 ${ids.length} 条数据`);
    }
    selectedRows.value = [];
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
    await UserAPI.batchUser({ ids, status });
    await refreshData();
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
