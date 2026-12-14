<template>
  <div ref="tableSelectRef" :style="'width:' + width">
    <ElPopover
      :visible="popoverVisible"
      :width="selectConfig.popover?.width ?? popoverWidth"
      placement="bottom-end"
      v-bind="selectConfig.popover"
      @show="handleShow"
    >
      <template #reference>
        <div @click="popoverVisible = !popoverVisible">
          <slot>
            <ElInput
              class="reference"
              :style="'width: 100%'"
              :model-value="text"
              :readonly="true"
              :placeholder="placeholder"
              :clearable="true"
              @clear="handleClear"
            >
              <template #suffix>
                <ElIcon
                  :style="{
                    transform: popoverVisible ? 'rotate(180deg)' : 'rotate(0)',
                    transition: 'transform .5s',
                  }"
                >
                  <ArrowDown />
                </ElIcon>
              </template>
            </ElInput>
          </slot>
        </div>
      </template>
      <!-- 弹出框内容 -->
      <div ref="popoverContentRef">
        <!-- 表单 -->
        <ElForm ref="formRef" :model="queryParams" :inline="true">
          <template v-for="item in selectConfig.formItems" :key="item.prop">
            <ElFormItem :label="item.label" :prop="item.prop">
              <!-- Input 输入框 -->
              <template v-if="item.type === 'input'">
                <template v-if="item.attrs?.type === 'number'">
                  <ElInput
                    v-model.number="queryParams[item.prop]"
                    v-bind="item.attrs"
                    @keyup.enter="handleQuery"
                  />
                </template>
                <template v-else>
                  <ElInput
                    v-model="queryParams[item.prop]"
                    v-bind="item.attrs"
                    @keyup.enter="handleQuery"
                  />
                </template>
              </template>
              <!-- Select 选择器 -->
              <template v-else-if="item.type === 'select'">
                <ElSelect v-model="queryParams[item.prop]" v-bind="item.attrs">
                  <template v-for="option in item.options" :key="String(option.value)">
                    <ElOption :label="option.label" :value="option.value" />
                  </template>
                </ElSelect>
              </template>
              <!-- TreeSelect 树形选择 -->
              <template v-else-if="item.type === 'tree-select'">
                <ElTreeSelect v-model="queryParams[item.prop]" v-bind="item.attrs" />
              </template>
              <!-- DatePicker 日期选择器 -->
              <template v-else-if="item.type === 'date-picker'">
                <ElDatePicker v-model="queryParams[item.prop]" v-bind="item.attrs" />
              </template>
              <!-- Input 输入框 -->
              <template v-else>
                <template v-if="item.attrs?.type === 'number'">
                  <ElInput
                    v-model.number="queryParams[item.prop]"
                    v-bind="item.attrs"
                    @keyup.enter="handleQuery"
                  />
                </template>
                <template v-else>
                  <ElInput
                    v-model="queryParams[item.prop]"
                    v-bind="item.attrs"
                    @keyup.enter="handleQuery"
                  />
                </template>
              </template>
            </ElFormItem>
          </template>
          <ElFormItem>
            <ElButton type="primary" :icon="Search" @click="handleQuery">{{
              t("tableSelect.search")
            }}</ElButton>
            <ElButton :icon="Refresh" @click="handleReset">{{ t("tableSelect.reset") }}</ElButton>
          </ElFormItem>
        </ElForm>
        <!-- 列表 -->
        <ElTable
          ref="tableRef"
          v-loading="loading"
          :data="pageData"
          :border="true"
          :max-height="250"
          :row-key="pk"
          :class="{ radio: !isMultiple }"
          @select="handleSelect"
          @select-all="handleSelectAll"
        >
          <template v-for="col in localTableColumns" :key="col.prop">
            <!-- 自定义 -->
            <template v-if="col.templet === 'custom'">
              <ElTableColumn v-bind="col">
                <template #default="scope">
                  <slot :name="col.slotName ?? col.prop" :prop="col.prop" v-bind="scope" />
                </template>
              </ElTableColumn>
            </template>
            <!-- 其他 -->
            <template v-else>
              <ElTableColumn v-bind="col" />
            </template>
          </template>
        </ElTable>
        <!-- 分页 -->
        <FaPagination
          class="mt-2"
          v-model:total="total"
          v-model:page="queryParams.page_no"
          v-model:limit="queryParams.page_size"
          @pagination="handlePagination"
        />
        <div class="feedback">
          <ElButton type="primary" size="small" @click="handleConfirm">
            {{ confirmText }}
          </ElButton>
          <ElButton type="danger" size="small" @click="handleClear">{{
            t("tableSelect.clear")
          }}</ElButton>
          <ElButton size="small" @click="handleClose">{{ t("tableSelect.close") }}</ElButton>
        </div>
      </div>
    </ElPopover>
  </div>
</template>

<script lang="ts" setup>
defineOptions({ name: "FaTableSelect" });

// 显式声明插槽类型（支持动态列插槽）
defineSlots<{
  [slotName: string]: (props: {
    row?: Record<string, unknown>;
    prop?: string;
    value?: unknown;
    [key: string]: unknown;
  }) => void;
}>();

import { ref, reactive, computed } from "vue";
import { ArrowDown, Refresh, Search } from "@element-plus/icons-vue";
import { onClickOutside, useResizeObserver } from "@vueuse/core";
import type { FormInstance, PopoverProps, TableInstance } from "element-plus";
import { ElMessage } from "element-plus";
import { t } from "@/locales";

/** 对象类型 */
export type IObject = object;
/** 定义接收的属性 */
export interface ISelectConfig<T = unknown> {
  /** 宽度 */
  width?: string;
  /** 占位符 */
  placeholder?: string;
  /** popover组件属性 */
  popover?: Partial<Omit<PopoverProps, "visible" | "v-model:visible">> & {
    width?: number | string;
  };
  /** 列表的网络请求函数(需返回promise) */
  indexAction: {
    bivarianceHack(_queryParams: T): Promise<{ total: number; list: IObject[] }>;
  }["bivarianceHack"];
  /** 主键名(跨页选择必填,默认为id) */
  pk?: string;
  /** 多选 */
  multiple?: boolean;
  /** 表单项 */
  formItems: Array<{
    /** 组件类型(如input,select等) */
    type?: "input" | "select" | "tree-select" | "date-picker";
    /** 标签文本 */
    label: string;
    /** 键名 */
    prop: string;
    /** 组件属性 */
    attrs?: Record<string, unknown>;
    /** 初始值 */
    initialValue?: unknown;
    /** 可选项(适用于select组件) */
    options?: { label: string; value: string | number | boolean }[];
  }>;
  /** 列选项 */
  tableColumns: Array<{
    type?: "default" | "selection" | "index" | "expand";
    label?: string;
    prop?: string;
    width?: string | number;
    [key: string]: unknown;
  }>;
}
interface Props {
  selectConfig: ISelectConfig;
  text?: string;
}

const props = withDefaults(defineProps<Props>(), {
  text: "",
});

// 自定义事件
interface Emits {
  confirmClick: [selection: IObject[]];
  clearClick: [];
}

const emit = defineEmits<Emits>();

// 主键
const pk = props.selectConfig.pk ?? "id";
// 是否多选
const isMultiple = props.selectConfig.multiple === true;
// 宽度
const width = computed(() => props.selectConfig.width ?? "100%");
// 占位符
const placeholder = computed(() => props.selectConfig.placeholder ?? t("tableSelect.placeholder"));
// 是否显示弹出框
const popoverVisible = ref(false);
// 加载状态
const loading = ref(false);
// 数据总数
const total = ref(0);
// 列表数据
const pageData = ref<IObject[]>([]);
// 每页条数
const page_size = 10;
// 搜索参数
const queryParams = reactive<{
  page_no: number;
  page_size: number;
  // eslint-disable-next-line no-restricted-syntax -- 动态表单字段名由运行时 selectConfig.formItems 决定，值随控件变化（string/number/Date/数组），unknown 会让模板 v-model 无法绑定；字段显式声明后可删除本豁免
  [key: string]: any;
}>({
  page_no: 1,
  page_size,
});

// 计算popover的宽度
const tableSelectRef = ref<HTMLElement | null>(null);
const popoverWidth = ref<string>(props.selectConfig.width ?? "100%");
useResizeObserver(tableSelectRef, (entries) => {
  popoverWidth.value = `${entries[0]!.contentRect.width}px`;
});

// 表单操作
const formRef = ref<FormInstance>();
// 初始化搜索条件
for (const item of props.selectConfig.formItems) {
  queryParams[item.prop] = item.initialValue ?? "";
}
// 重置操作
function handleReset() {
  formRef.value?.resetFields();
  fetchPageData(true);
}
// 查询操作
function handleQuery() {
  fetchPageData(true);
}

// 获取分页数据
async function fetchPageData(isRestart = false) {
  loading.value = true;
  if (isRestart) {
    queryParams.page_no = 1;
    queryParams.page_size = page_size;
  }
  try {
    const data = await props.selectConfig.indexAction(queryParams);
    total.value = data.total;
    pageData.value = data.list;
  } finally {
    loading.value = false;
  }
}

// 列表操作
const tableRef = ref<TableInstance>();
// 不直接修改 props，用 computed 派生一份本地副本
const localTableColumns = computed(() =>
  props.selectConfig.tableColumns.map((col) =>
    col.type === "selection" ? { ...col, reserveSelection: true } : col
  )
);
// 选择
const selectedItems = ref<IObject[]>([]);
const confirmText = computed(() => {
  return selectedItems.value.length > 0
    ? t("tableSelect.confirmWithCount", { count: selectedItems.value.length })
    : t("tableSelect.confirm");
});
function handleSelect(selection: IObject[]) {
  if (isMultiple || selection.length === 0) {
    // 多选
    selectedItems.value = selection;
  } else {
    // 单选
    const selected = selection[selection.length - 1];
    if (!selected) return;
    selectedItems.value = [selected];
    tableRef.value?.clearSelection();
    tableRef.value?.toggleRowSelection(selected, true);
    tableRef.value?.setCurrentRow(selected);
  }
}
function handleSelectAll(selection: IObject[]) {
  if (isMultiple) {
    selectedItems.value = selection;
  }
}
// 分页
function handlePagination() {
  fetchPageData();
}

// 弹出框
const isInit = ref(false);
// 显示
function handleShow() {
  if (isInit.value === false) {
    isInit.value = true;
    fetchPageData();
  }
}
// 确定
function handleConfirm() {
  if (selectedItems.value.length === 0) {
    ElMessage.error(t("tableSelect.selectDataError"));
    return;
  }
  popoverVisible.value = false;
  emit("confirmClick", selectedItems.value);
}
// 清空
function handleClear() {
  tableRef.value?.clearSelection();
  selectedItems.value = [];
  emit("clearClick");
}
// 关闭
function handleClose() {
  popoverVisible.value = false;
}
const popoverContentRef = ref<HTMLElement | null>(null);
onClickOutside(tableSelectRef, () => (popoverVisible.value = false), {
  ignore: [popoverContentRef, ".el-select__popper"],
});
</script>

<style scoped lang="scss">
.reference :deep(.el-input__wrapper),
.reference :deep(.el-input__inner) {
  cursor: pointer;
}

.feedback {
  display: flex;
  justify-content: flex-end;
  margin-top: 6px;
}

.radio :deep(.el-table__header th.el-table__cell:nth-child(1) .el-checkbox) {
  visibility: hidden;
}
</style>
