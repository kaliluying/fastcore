<!-- 日志管理：登录日志 + 操作日志 -->
<template>
  <div class="fa-full-height management-page">
    <FaPageHeader :title="t('system.log.title')" :description="t('system.log.description')">
      <template #actions>
        <ElButton
          :aria-expanded="showActiveFilters"
          :aria-controls="activeTab === 'operation' ? 'operation-filters' : 'login-filters'"
          @click="showActiveFilters = !showActiveFilters"
        >
          {{
            showActiveFilters ? t("system.crud.collapseFilters") : t("system.crud.expandFilters")
          }}
        </ElButton>
        <ElButton :loading="activeLoading" @click="refreshActiveList">{{
          t("system.crud.refreshList")
        }}</ElButton>
      </template>
    </FaPageHeader>
    <div class="fa-management-page">
      <ElTabs v-model="activeTab" class="management-log-tabs">
        <ElTabPane :label="t('system.log.operationTab')" name="operation">
          <FaSearchBar
            id="operation-filters"
            v-show="opShowSearchBar"
            ref="opSearchBarRef"
            v-model="opSearchForm"
            :items="opSearchItems"
            :rules="opSearchBarRules"
            :is-expand="false"
            :show-expand="true"
            :show-reset="true"
            :show-search="true"
            :disabled-search="false"
            :default-expanded="false"
            include-audit
            @search="handleOpSearch"
            @reset="onOpResetSearch"
          />

          <ElCard
            shadow="never"
            class="fa-table-card"
            :style="{ 'margin-top': opShowSearchBar ? '12px' : '0' }"
          >
            <div class="management-list-heading">
              <h2>{{ t("system.log.operationListHeading") }}</h2>
              <span role="status">{{
                t("system.log.selectedCount", { count: opSelectedIds.length })
              }}</span>
            </div>
            <FaTableHeader
              v-model:columns="opColumnChecks"
              layout="size,fullscreen,columns,rowDrag,settings"
              :loading="opLoading"
            >
              <template #left>
                <FaTableHeaderLeft
                  :remove-ids="opSelectedIds"
                  :perm-export="['module_system:log:export']"
                  :perm-delete="['module_system:log:delete']"
                  :delete-loading="opBatchDeleting"
                  @export="openOpExport"
                  @delete="handleOpBatchDelete"
                />
              </template>
            </FaTableHeader>

            <FaTable
              ref="opTableRef"
              :loading="opLoading"
              :error="opError"
              :data="opData"
              :columns="opDisplayColumns"
              :pagination="opPagination"
              :scrollbar-tabindex="0"
              :empty-text="t('system.log.opEmptyText')"
              @retry="opRefreshData"
              @selection-change="onOpTableSelectionChange"
              @pagination:size-change="opHandleSizeChange"
              @pagination:current-change="opHandleCurrentChange"
            />
          </ElCard>

          <FaDialog
            v-model="opDialogVisible.visible"
            :title="opDialogVisible.title"
            width="min(960px, calc(100vw - 24px))"
            dialog-class="crud-embed-dialog"
            modal-class="crud-embed-dialog"
            form-mode="detail"
            :confirm-text="t('system.crud.close')"
            @confirm="handleOpCloseDialog"
          >
            <FaDescriptions
              :column="isCompact ? 2 : 8"
              :data="opFormData"
              :items="opDetailItems"
              :label-width="isCompact ? '88px' : '200px'"
              max-height="75vh"
            >
              <template #request_method="{ row }">
                <ElTag :type="getMethodType(row?.request_method as string)">{{
                  row?.request_method
                }}</ElTag>
              </template>
              <template #response_code="{ row }">
                <ElTag :type="getStatusCodeType(row?.response_code as number)">{{
                  row?.response_code
                }}</ElTag>
              </template>
              <template #request_payload="{ row }">
                <FaJsonPretty
                  :value="(row as OperationLogTable | null)?.request_payload"
                  height="80px"
                />
              </template>
              <template #response_json="{ row }">
                <FaJsonPretty
                  :value="(row as OperationLogTable | null)?.response_json"
                  height="140px"
                />
              </template>
            </FaDescriptions>
          </FaDialog>

          <FaExportDialog
            v-model="opExportVisible"
            :content-config="opExportContentConfig"
            :query-params="opExportQueryParams"
            :page-data="opData"
            :selection-data="opSelectedRows"
          />
        </ElTabPane>

        <ElTabPane :label="t('system.log.loginTab')" name="login">
          <FaSearchBar
            id="login-filters"
            v-show="loginShowSearchBar"
            ref="loginSearchBarRef"
            v-model="loginSearchForm"
            :items="loginSearchItems"
            :rules="loginSearchBarRules"
            :is-expand="false"
            :show-expand="true"
            :show-reset="true"
            :show-search="true"
            :disabled-search="false"
            :default-expanded="false"
            include-audit
            @search="handleLoginSearch"
            @reset="onLoginResetSearch"
          />

          <ElCard
            shadow="never"
            class="fa-table-card"
            :style="{ 'margin-top': loginShowSearchBar ? '12px' : '0' }"
          >
            <div class="management-list-heading">
              <h2>{{ t("system.log.loginListHeading") }}</h2>
              <span role="status">{{
                t("system.log.selectedCount", { count: loginSelectedIds.length })
              }}</span>
            </div>
            <FaTableHeader
              v-model:columns="loginColumnChecks"
              layout="size,fullscreen,columns,rowDrag,settings"
              :loading="loginLoading"
            >
              <template #left>
                <FaTableHeaderLeft
                  :remove-ids="loginSelectedIds"
                  :perm-delete="['module_system:login_log:delete']"
                  :delete-loading="loginBatchDeleting"
                  @delete="handleLoginBatchDelete"
                />
              </template>
            </FaTableHeader>

            <FaTable
              ref="loginTableRef"
              :loading="loginLoading"
              :error="loginError"
              :data="loginData"
              :columns="loginDisplayColumns"
              :pagination="loginPagination"
              :scrollbar-tabindex="0"
              :empty-text="t('system.log.loginEmptyText')"
              @retry="loginRefreshData"
              @selection-change="onLoginTableSelectionChange"
              @pagination:size-change="loginHandleSizeChange"
              @pagination:current-change="loginHandleCurrentChange"
            />
          </ElCard>

          <FaDialog
            v-model="loginDialogVisible.visible"
            :title="loginDialogVisible.title"
            width="min(640px, calc(100vw - 24px))"
            dialog-class="crud-embed-dialog"
            modal-class="crud-embed-dialog"
            form-mode="detail"
            :confirm-text="t('system.crud.close')"
            @confirm="handleLoginCloseDialog"
          >
            <FaDescriptions
              :column="2"
              :data="loginFormData"
              :items="loginDetailItems"
              :label-width="isCompact ? '88px' : '120px'"
              max-height="75vh"
            >
              <template #status="{ row }">
                <ElTag :type="row?.status === 1 ? 'success' : 'danger'">{{
                  row?.status === 1 ? t("system.log.statusSuccess") : t("system.log.statusFailed")
                }}</ElTag>
              </template>
            </FaDescriptions>
          </FaDialog>
        </ElTabPane>
      </ElTabs>
    </div>
  </div>
</template>

<script setup lang="ts">
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
import { h } from "vue";
import { useWindowSize } from "@vueuse/core";
import { useTable } from "@/hooks/core/useTable";
import { useImportExport } from "@/hooks/core/useImportExport";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { confirmDelete, confirmBatchDelete } from "@/hooks/core/useConfirm";
import { cleanEmptyArrayParams, stripPaginationParams } from "@/utils/query";
import { DATE_TIME_FORMAT } from "@/utils/common";
import type { ColumnOption } from "@/types/component";
import OperationLogAPI, {
  type OperationLogExportQuery,
  type OperationLogTable,
  type LoginLogTable,
  LoginLogAPI,
} from "@/api/module_system/log";
import { useAuth } from "@/hooks/core/useAuth";
import {
  renderTableOperationCell,
  type TableOperationAction,
  resolveStatusColumns,
  type StatusType,
} from "@utils";
import type { IObject } from "@/components/modal/types";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { DescriptionsItem } from "@/components/others/fa-descriptions/index.vue";
import FaStatusTag from "@/components/others/fa-status-tag/index.vue";
import FaCopyButton from "@/components/others/fa-copy-button/index.vue";
import { t } from "@/locales";

defineOptions({
  name: "Log",
  inheritAttrs: false,
});

const { hasAuth } = useAuth();
const { width } = useWindowSize();
const isCompact = computed(() => width.value <= 640);

const activeTab = ref<"operation" | "login">("operation");

// ==================== 操作日志 ====================

type OpSearchForm = {
  request_path?: string;
  created_id?: number;
  created_time?: string[];
};

const opSearchForm = ref<OpSearchForm>({
  request_path: undefined,
  created_id: undefined,
  created_time: undefined,
});
const opShowSearchBar = ref(true);
const opSearchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const opSearchBarRules: Record<string, unknown> = {};

const opSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: t("system.log.requestPath"),
    key: "request_path",
    type: "input",
    placeholder: t("system.log.requestPathPlaceholder"),
    clearable: true,
    span: 6,
  },
]);

function buildOpReplaceParams(p: OpSearchForm): Record<string, unknown> {
  return {
    request_path: p.request_path,
    created_id: p.created_id,
    created_time:
      Array.isArray(p.created_time) && p.created_time.length === 2 ? p.created_time : undefined,
  };
}

const opTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const {
  selectedRows: opSelectedRows,
  selectedIds: opSelectedIds,
  batchDeleting: opBatchDeleting,
  onTableSelectionChange: onOpTableSelectionChange,
} = useTableSelection<OperationLogTable>();

const {
  columns: opColumns,
  columnChecks: opColumnChecks,
  data: opData,
  loading: opLoading,
  error: opError,
  pagination: opPagination,
  searchParams: opSearchParams,
  getData: opGetData,
  replaceSearchParams: opReplaceSearchParams,
  resetSearchParams: opResetSearchParams,
  handleSizeChange: opHandleSizeChange,
  handleCurrentChange: opHandleCurrentChange,
  refreshData: opRefreshData,
  refreshRemove: opRefreshRemove,
} = useTable({
  core: {
    apiFn: OperationLogAPI.list,
    apiParams: { page_no: 1, page_size: 10 },
    columnsFactory: (): ColumnOption<OperationLogTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: t("system.crud.index") },
      {
        prop: "request_path",
        label: t("system.log.requestPath"),
        minWidth: 200,
        showOverflowTooltip: true,
      },
      {
        prop: "request_method",
        label: t("system.log.requestMethod"),
        minWidth: 100,
        formatter: (row: OperationLogTable) =>
          h(FaStatusTag, {
            type: getMethodType(row.request_method),
            label: row.request_method ?? "",
          }),
      },
      {
        prop: "response_code",
        label: t("system.log.responseCode"),
        minWidth: 100,
        formatter: (row: OperationLogTable) =>
          h(FaStatusTag, {
            type: getStatusCodeType(row.response_code),
            label: String(row.response_code ?? ""),
          }),
      },
      { prop: "process_time", label: t("system.log.processTime"), minWidth: 120 },
      {
        prop: "description",
        label: t("system.crud.description"),
        minWidth: 120,
        showOverflowTooltip: true,
      },
      {
        prop: "created_time",
        label: t("system.crud.createdTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "operation",
        label: t("system.crud.operation"),
        width: 160,
        fixed: "right",
        align: "right",
        formatter: (row: OperationLogTable) => formatOpActionCell(row),
      },
    ],
  },
});

const opCrudCols = computed(
  () =>
    opColumns?.value?.map((c: ColumnOption<OperationLogTable>) => ({
      prop: c.prop,
      label: c.label,
      type:
        (c as { type?: string }).type === "selection"
          ? ("selection" as const)
          : ("default" as const),
      show: true,
    })) ?? []
);

const opExportQueryParams = computed(() => {
  const sp = stripPaginationParams(opSearchParams as Record<string, unknown>);
  return cleanEmptyArrayParams({ ...sp }) as OperationLogExportQuery;
});

const opExportContentConfig = computed(() => ({
  permPrefix: "module_system:log",
  cols: opCrudCols.value,
  exportsBlobAction: async (params: IObject) => {
    const res = await OperationLogAPI.export(
      cleanEmptyArrayParams({
        ...opExportQueryParams.value,
        ...params,
      }) as OperationLogExportQuery
    );
    return res.data as Blob;
  },
}));

const opFormData = ref<OperationLogTable>({} as OperationLogTable);

const opDetailItems = computed<DescriptionsItem[]>(() => [
  { label: t("system.crud.description"), prop: "description", span: 8 },
  { label: t("system.log.requestPath"), prop: "request_path" },
  { label: t("system.log.requestMethod"), prop: "request_method", slot: "request_method" },
  { label: t("system.log.responseStatusCode"), prop: "response_code", slot: "response_code" },
  { label: t("system.log.processTime"), prop: "process_time" },
  {
    label: t("system.log.requestPayload"),
    prop: "request_payload",
    slot: "request_payload",
    span: 8,
  },
  { label: t("system.log.responseJson"), prop: "response_json", slot: "response_json", span: 8 },
  { label: t("system.crud.createdTime"), prop: "created_time" },
]);

const { dialogVisible: opDialogVisible, closeDialog: opCloseDialog } = useCrudDialog();
const { exportVisible: opExportVisible, openExport: openOpExport } = useImportExport();

async function handleOpSearch(params: OpSearchForm) {
  await opSearchBarRef.value?.validate?.();
  opReplaceSearchParams(buildOpReplaceParams(params));
  opGetData();
}

function onOpResetSearch() {
  opSearchForm.value = { request_path: undefined, created_id: undefined, created_time: undefined };
  void opResetSearchParams();
}

async function handleOpCloseDialog() {
  opCloseDialog();
  Object.assign(opFormData.value, {});
}

async function handleOpOpenDetail(id: number) {
  opDialogVisible.title = t("system.log.opDetailTitle");
  const response = await OperationLogAPI.detail(id);
  Object.assign(opFormData.value, response.data.data ?? {});
  opDialogVisible.visible = true;
}

async function deleteOpRow(id: number) {
  try {
    await confirmDelete();
    await OperationLogAPI.delete([id]);
    opTableRef.value?.elTableRef?.clearSelection();
    await opRefreshRemove();
  } catch {
    /* 用户取消 */
  }
}

function buildOpRowActions(row: OperationLogTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "detail",
      label: t("system.crud.detail"),
      artType: "view",
      perm: "module_system:log:detail",
      run: () => {
        if (row.id != null) void handleOpOpenDetail(row.id);
      },
    },
    {
      key: "delete",
      label: t("system.crud.delete"),
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_system:log:delete",
      run: () => {
        if (row.id != null) deleteOpRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatOpActionCell(row: OperationLogTable) {
  return renderTableOperationCell(buildOpRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 log-table-actions",
  });
}

async function handleOpBatchDelete() {
  const ids = opSelectedIds.value;
  if (ids.length === 0) return;
  try {
    await confirmBatchDelete(ids.length);
    opBatchDeleting.value = true;
    await OperationLogAPI.delete(ids);
    opTableRef.value?.elTableRef?.clearSelection();
    await opRefreshRemove();
  } catch {
    /* 用户取消 */
  } finally {
    opBatchDeleting.value = false;
  }
}

// ==================== 登录日志 ====================

type LoginSearchForm = { username?: string; status?: number; created_time?: string[] };

const loginSearchForm = ref<LoginSearchForm>({
  username: undefined,
  status: undefined,
  created_time: undefined,
});
const loginShowSearchBar = ref(true);
const loginSearchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const loginSearchBarRules: Record<string, unknown> = {};

const loginStatusOptions = computed(() => [
  { label: t("system.log.statusSuccess"), value: 1 },
  { label: t("system.log.statusFailed"), value: 2 },
]);

const loginSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: t("system.log.username"),
    key: "username",
    type: "input",
    placeholder: t("system.log.usernamePlaceholder"),
    clearable: true,
    span: 6,
  },
  {
    label: t("system.log.loginStatus"),
    key: "status",
    type: "select",
    props: {
      placeholder: t("system.crud.selectStatusPlaceholder"),
      options: loginStatusOptions.value,
      clearable: true,
    },
    span: 6,
  },
  {
    label: t("system.log.loginTime"),
    key: "created_time",
    type: "datetimerange",
    span: 6,
    props: {
      type: "datetimerange",
      rangeSeparator: t("system.crud.rangeSeparator"),
      startPlaceholder: t("system.crud.startDate"),
      endPlaceholder: t("system.crud.endDate"),
      format: DATE_TIME_FORMAT,
      valueFormat: DATE_TIME_FORMAT,
      style: { width: "100%" },
    },
  },
]);

function buildLoginReplaceParams(p: LoginSearchForm): Record<string, unknown> {
  return {
    username: p.username || undefined,
    status:
      p.status !== undefined && p.status !== null && String(p.status) !== ""
        ? Number(p.status)
        : undefined,
    created_time:
      Array.isArray(p.created_time) && p.created_time.length === 2 ? p.created_time : undefined,
  };
}

const loginTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const {
  selectedIds: loginSelectedIds,
  batchDeleting: loginBatchDeleting,
  onTableSelectionChange: onLoginTableSelectionChange,
} = useTableSelection<LoginLogTable>();

const {
  columns: loginColumns,
  columnChecks: loginColumnChecks,
  data: loginData,
  loading: loginLoading,
  error: loginError,
  pagination: loginPagination,
  getData: loginGetData,
  replaceSearchParams: loginReplaceSearchParams,
  resetSearchParams: loginResetSearchParams,
  handleSizeChange: loginHandleSizeChange,
  handleCurrentChange: loginHandleCurrentChange,
  refreshData: loginRefreshData,
  refreshRemove: loginRefreshRemove,
} = useTable({
  core: {
    apiFn: LoginLogAPI.list,
    apiParams: { page_no: 1, page_size: 10 },
    columnsFactory: resolveStatusColumns<LoginLogTable>(() => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: t("system.crud.index") },
      {
        prop: "status",
        label: t("system.log.loginStatus"),
        width: 88,
        status: {
          1: { type: "success", text: t("system.log.statusSuccess") },
          2: { type: "danger", text: t("system.log.statusFailed") },
          0: { type: "danger", text: t("system.log.statusFailed") },
        },
      },
      {
        prop: "username",
        label: t("system.log.username"),
        minWidth: 120,
        showOverflowTooltip: true,
      },
      {
        prop: "login_ip",
        label: t("system.log.loginIp"),
        minWidth: 140,
        formatter: (row: LoginLogTable) =>
          h("span", { class: "inline-flex items-center gap-0.5" }, [
            row.login_ip ?? "",
            row.login_ip
              ? h(FaCopyButton, { text: row.login_ip, style: { marginLeft: "2px" } })
              : null,
          ]),
      },
      {
        prop: "login_location",
        label: t("system.log.loginLocation"),
        minWidth: 160,
        showOverflowTooltip: true,
      },
      { prop: "request_os", label: t("system.log.os"), minWidth: 120 },
      {
        prop: "request_browser",
        label: t("system.log.browser"),
        minWidth: 180,
        showOverflowTooltip: true,
      },
      { prop: "msg", label: t("system.log.msg"), minWidth: 200, showOverflowTooltip: true },
      {
        prop: "created_time",
        label: t("system.log.loginTime"),
        width: 168,
        showOverflowTooltip: true,
      },
      {
        prop: "operation",
        label: t("system.crud.operation"),
        width: 120,
        fixed: "right",
        align: "right",
        formatter: (row: LoginLogTable) => formatLoginActionCell(row),
      },
    ]),
  },
});

const loginFormData = ref<LoginLogTable>({} as LoginLogTable);

const loginDetailItems = computed(() => [
  { label: t("system.log.loginStatus"), prop: "status", slot: "status" },
  { label: t("system.log.username"), prop: "username" },
  { label: t("system.log.loginIp"), prop: "login_ip" },
  { label: t("system.log.loginLocation"), prop: "login_location" },
  { label: t("system.log.os"), prop: "request_os" },
  { label: t("system.log.browser"), prop: "request_browser" },
  { label: t("system.log.msg"), prop: "msg", span: 2 },
  { label: t("system.log.loginTime"), prop: "created_time" },
]);

const { dialogVisible: loginDialogVisible, closeDialog: loginCloseDialog } = useCrudDialog();

async function handleLoginSearch(params: LoginSearchForm) {
  await loginSearchBarRef.value?.validate?.();
  loginReplaceSearchParams(buildLoginReplaceParams(params));
  loginGetData();
}

function onLoginResetSearch() {
  loginSearchForm.value = { username: undefined, status: undefined, created_time: undefined };
  void loginResetSearchParams();
}

async function handleLoginOpenDetail(id: number) {
  loginDialogVisible.title = t("system.log.loginDetailTitle");
  const response = await LoginLogAPI.detail(id);
  Object.assign(loginFormData.value, response.data.data ?? {});
  loginDialogVisible.visible = true;
}

function handleLoginCloseDialog() {
  loginCloseDialog();
}

async function deleteLoginRow(id: number) {
  try {
    await confirmDelete();
    await LoginLogAPI.delete([id]);
    loginTableRef.value?.elTableRef?.clearSelection();
    await loginRefreshRemove();
  } catch {
    /* 用户取消 */
  }
}

function buildLoginRowActions(row: LoginLogTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "detail",
      label: t("system.crud.detail"),
      artType: "view",
      perm: "module_system:login_log:query",
      run: () => {
        if (row.id != null) void handleLoginOpenDetail(row.id);
      },
    },
    {
      key: "delete",
      label: t("system.crud.delete"),
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_system:login_log:delete",
      run: () => {
        if (row.id != null) deleteLoginRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatLoginActionCell(row: LoginLogTable) {
  return renderTableOperationCell(buildLoginRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 loginlog-table-actions",
  });
}

async function handleLoginBatchDelete() {
  const ids = loginSelectedIds.value;
  if (ids.length === 0) return;
  try {
    await confirmBatchDelete(ids.length);
    loginBatchDeleting.value = true;
    await LoginLogAPI.delete(ids);
    loginTableRef.value?.elTableRef?.clearSelection();
    await loginRefreshRemove();
  } catch {
    /* 用户取消 */
  } finally {
    loginBatchDeleting.value = false;
  }
}

// 修复：登录日志 tab 在组件挂载时数据已请求但 DOM 未就绪，首次切换到时重新请求
const loginTabLoaded = ref(false);
watch(activeTab, (tab) => {
  if (tab === "login" && !loginTabLoaded.value) {
    loginTabLoaded.value = true;
    nextTick(() => {
      loginGetData();
    });
  }
});

// ==================== 通用 ====================

function getStatusCodeType(code?: number): StatusType {
  if (code === undefined) return "info";
  if (code >= 200 && code < 300) return "success";
  if (code >= 300 && code < 400) return "warning";
  return "danger";
}

const opDisplayColumns = computed(() =>
  isCompact.value
    ? (opColumns?.value?.map((column: ColumnOption<OperationLogTable>) => ({
        ...column,
        fixed: undefined,
      })) ?? [])
    : (opColumns?.value ?? [])
);
const loginDisplayColumns = computed(() =>
  isCompact.value
    ? (loginColumns?.value?.map((column: ColumnOption<LoginLogTable>) => ({
        ...column,
        fixed: undefined,
      })) ?? [])
    : (loginColumns?.value ?? [])
);
const activeLoading = computed(() =>
  activeTab.value === "operation" ? opLoading.value : loginLoading.value
);
const showActiveFilters = computed({
  get: () => (activeTab.value === "operation" ? opShowSearchBar.value : loginShowSearchBar.value),
  set: (visible: boolean) => {
    if (activeTab.value === "operation") opShowSearchBar.value = visible;
    else loginShowSearchBar.value = visible;
  },
});

function refreshActiveList() {
  return activeTab.value === "operation" ? opRefreshData() : loginRefreshData();
}

function getMethodType(method?: string): StatusType {
  if (method === undefined) return "info";
  if (method === "GET") return "info";
  if (method === "POST") return "success";
  if (method === "PUT" || method === "PATCH") return "warning";
  if (method === "DELETE") return "danger";
  return "info";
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

    :deep(.el-tabs__item) {
      min-height: 44px;
    }
  }

  .management-form :deep(.el-radio),
  .management-form :deep(.el-checkbox) {
    min-height: 44px;
  }
}

:deep(.el-tabs) {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

:deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow: visible;
}

:deep(.el-tab-pane) {
  display: flex;
  flex-direction: column;
  height: 100%;
}
</style>
