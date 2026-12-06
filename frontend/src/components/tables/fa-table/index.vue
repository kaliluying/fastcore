<!--
  FaTable：ElTable 透传 + 分页 + 列渲染约定。
  - 属性 / 事件 / 插槽与 EP 文档一致；样式可由 tableStore 与 props 覆盖。
  - 暴露 `elTableRef`、`scrollToTop`；formatter 列见 TableFormatterOutlet 注释。
-->
<template>
  <div class="fa-table" :class="{ 'is-empty': isEmpty }">
    <div class="fa-table__main">
      <div v-if="virtual" class="fa-table__virtual-wrap" v-loading="!!loading">
        <ElAutoResizer>
          <template #default="{ height: autoHeight, width: autoWidth }">
            <ElTableV2
              ref="elTableV2Ref"
              :columns="v2Columns"
              :data="(data as Record<string, unknown>[]) || []"
              :width="autoWidth"
              :height="autoHeight"
              :row-height="estimatedRowHeight"
              fixed
            >
              <template v-if="isEmpty" #empty>
                <div v-if="loading"></div>
                <FaAsyncState
                  v-else-if="error"
                  state="error"
                  :title="t('tableExtra.loadFailed')"
                  :description="error.message"
                >
                  <template #action>
                    <ElButton type="primary" plain @click="emit('retry')">{{
                      t("tableExtra.retry")
                    }}</ElButton>
                  </template>
                </FaAsyncState>
                <ElEmpty v-else :description="resolvedEmptyText" :image-size="80" />
              </template>
            </ElTableV2>
          </template>
        </ElAutoResizer>
      </div>

      <VueDraggable
        v-else
        class="fa-table__drag-wrap"
        target="tbody"
        v-model="dragModel"
        :animation="150"
        :disabled="rowDragDisabled"
        @end="onRowDragEnd"
      >
        <ElTable ref="elTableRef" v-loading="!!loading" v-bind="mergedTableProps">
          <template v-for="col in columns" :key="col.prop || col.type">
            <ElTableColumn v-if="col.type === 'globalIndex'" v-bind="{ ...col }">
              <template #default="{ $index }">
                <span>{{ getGlobalIndex($index) }}</span>
              </template>
            </ElTableColumn>
            <ElTableColumn v-else-if="col.type === 'expand'" v-bind="cleanColumnProps(col)">
              <template #default="{ row: expandRow }">
                <component :is="col.formatter ? col.formatter(expandRow) : null" />
              </template>
            </ElTableColumn>
            <ElTableColumn v-else v-bind="cleanBodyColumnProps(col)">
              <template #header="headerScope">
                <component
                  v-if="col.useHeaderSlot && col.prop"
                  :is="() => renderColumnHeader(headerScope, col)"
                />
              </template>
              <template #default="slotScope">
                <component
                  v-if="col.useSlot && col.prop && shouldRenderSlotScope(slotScope)"
                  :is="() => renderCellSlot(slotScope, col)"
                />
                <TableFormatterOutlet
                  v-else-if="col.formatter && !col.useSlot && shouldRenderSlotScope(slotScope)"
                  :column="col"
                  :record="slotScope.row"
                />
              </template>
            </ElTableColumn>
          </template>
          <slot v-if="$slots.default" />
          <template #empty>
            <div v-if="loading"></div>
            <FaAsyncState
              v-else-if="error"
              state="error"
              :title="t('tableExtra.loadFailed')"
              :description="error.message"
            >
              <template #action>
                <ElButton type="primary" plain @click="emit('retry')">{{
                  t("tableExtra.retry")
                }}</ElButton>
              </template>
            </FaAsyncState>
            <ElEmpty v-else :description="resolvedEmptyText" :image-size="80" />
          </template>
        </ElTable>
      </VueDraggable>
    </div>

    <div
      class="pagination custom-pagination"
      v-if="showPagination"
      :class="mergedPaginationOptions?.align"
      ref="paginationRef"
    >
      <FaPagination
        v-if="pagination"
        :page="pagination.current"
        :limit="pagination.size"
        :total="pagination.total"
        :page-sizes="mergedPaginationOptions.pageSizes"
        :layout="mergedPaginationOptions.layout"
        :background="mergedPaginationOptions.background ?? true"
        :disabled="!!loading"
        :hidden="paginationHidden"
        :pager-count="mergedPaginationOptions.pagerCount"
        :size="mergedPaginationOptions.size"
        @pagination="handlePaginationEvent"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  ref,
  computed,
  nextTick,
  watchEffect,
  getCurrentInstance,
  useAttrs,
  useSlots,
  isVNode,
  createVNode,
  createTextVNode,
  Fragment,
  h,
  defineComponent,
  type PropType,
  type VNode,
  type VNodeChild,
} from "vue";
import {
  TableV2FixedDir,
  type Column as TableV2Column,
  type TableInstance,
  type TableProps,
  type TableV2Instance,
} from "element-plus";
import { storeToRefs } from "pinia";
import type { ColumnOption } from "@/types";
import { useTableStore } from "@stores";
import { useCommon } from "@/hooks/core/useCommon";
import { useTableHeight } from "@/hooks/core/useTableHeight";
import { useWindowSize } from "@vueuse/core";
import { VueDraggable } from "vue-draggable-plus";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { t } from "@/locales";

defineOptions({ name: "FaTable" });

const { width } = useWindowSize();
const elTableRef = ref<TableInstance | null>(null);
const elTableV2Ref = ref<TableV2Instance | null>(null);
const paginationRef = ref<HTMLElement>();
const tableHeaderRef = ref<HTMLElement>();
const tableStore = useTableStore();
const slots = useSlots();
const {
  isBorder,
  isZebra,
  tableSize,
  isFullScreen,
  isHeaderBackground,
  isRowDrag,
  highlightCurrentRow,
} = storeToRefs(tableStore);

/** 分页配置接口 */
interface PaginationConfig {
  /** 当前页码 */
  current: number;
  /** 每页显示条目个数 */
  size: number;
  /** 总条目数 */
  total: number;
}

/** 分页器配置选项接口 */
interface PaginationOptions {
  /** 每页显示个数选择器的选项列表 */
  pageSizes?: number[];
  /** 分页器的对齐方式 */
  align?: "left" | "center" | "right";
  /** 分页器的布局 */
  layout?: string;
  /** 是否显示分页器背景 */
  background?: boolean;
  /** 只有一页时是否隐藏分页器 */
  hideOnSinglePage?: boolean;
  /** 分页器的大小 */
  size?: "small" | "default" | "large";
  /** 分页器的页码数量 */
  pagerCount?: number;
}

/** FaTable 组件的 Props 接口 */
interface Props extends TableProps<Record<string, unknown>> {
  /** 加载状态 */
  loading?: boolean;
  error?: { message: string } | null;
  /** 列渲染配置 */
  columns?: ColumnOption[];
  /** 分页状态 */
  pagination?: PaginationConfig;
  /** 分页配置 */
  paginationOptions?: PaginationOptions;
  /** 空数据表格高度 */
  emptyHeight?: string;
  /** 空数据时显示的文本 */
  emptyText?: string;
  /** 是否开启 FaTableHeader，解决表格高度自适应问题 */
  showTableHeader?: boolean;
  /** 为 true 时关闭行拖拽（忽略工具栏「行拖拽」开关） */
  disableRowDrag?: boolean;
  /** 是否开启虚拟滚动（适用于单页大批量数据展示场景） */
  virtual?: boolean;
  /** 虚拟滚动单行高度，默认 50 */
  estimatedRowHeight?: number;
}

const props = withDefaults(defineProps<Props>(), {
  columns: () => [],
  fit: true,
  showHeader: true,
  stripe: undefined,
  border: undefined,
  size: undefined,
  emptyHeight: "100%",
  emptyText: undefined,
  showTableHeader: true,
  disableRowDrag: false,
  virtual: false,
  estimatedRowHeight: 50,
});
const resolvedEmptyText = computed(() => props.emptyText || t("tableExtra.emptyText"));
const instance = getCurrentInstance();
const attrs = useAttrs();

/** 仅当调用方显式传入对应 prop 时视为「固定」，否则交由表格 store */
const hasExplicitTableProp = (propName: string): boolean => {
  const rawProps = (instance?.vnode.props || {}) as Record<string, unknown>;
  const kebabName = propName.replace(/[A-Z]/g, (match) => `-${match.toLowerCase()}`);
  return propName in rawProps || kebabName in rawProps;
};

const LAYOUT = {
  MOBILE: "prev, next, total",
  IPAD: "prev, pager, next, jumper, total",
  DESKTOP: "total, prev, pager, next, sizes, jumper",
};

const layout = computed(() => {
  if (width.value < 768) {
    return LAYOUT.MOBILE;
  } else if (width.value < 1024) {
    return LAYOUT.IPAD;
  } else {
    return LAYOUT.DESKTOP;
  }
});

// 默认分页常量
const DEFAULT_PAGINATION_OPTIONS: PaginationOptions = {
  pageSizes: [10, 20, 30, 50, 100],
  align: "center",
  background: true,
  hideOnSinglePage: false,
  size: "default",
};

// 合并分页配置
const mergedPaginationOptions = computed(() => ({
  ...DEFAULT_PAGINATION_OPTIONS,
  layout: layout.value,
  pagerCount: width.value > 1200 ? 7 : 5,
  ...props.paginationOptions,
}));

/** 对齐 ElPagination hide-on-single-page，交给封装组件的 hidden */
const paginationHidden = computed(() => {
  const p = props.pagination;
  const opts = mergedPaginationOptions.value;
  if (!p || !opts.hideOnSinglePage) return false;
  const size = p.size || 10;
  const total = p.total ?? 0;
  if (total <= 0) return false;
  return Math.ceil(total / size) <= 1;
});

// 边框 (优先级：props > store)
const border = computed(() => props.border ?? isBorder.value);
// 斑马纹
const stripe = computed(() => props.stripe ?? isZebra.value);
// 表格尺寸
const size = computed(() => props.size ?? tableSize.value);
// 数据是否为空
const isEmpty = computed(() => props.data?.length === 0);

const paginationHeight = ref(0);
const tableHeaderHeight = ref(0);

// 使用 useResizeObserver 监听分页器高度变化
useResizeObserver(paginationRef, (entries) => {
  const entry = entries[0];
  if (entry) {
    // 使用 requestAnimationFrame 避免 ResizeObserver loop 警告
    requestAnimationFrame(() => {
      paginationHeight.value = entry.contentRect.height;
    });
  }
});

// 使用 useResizeObserver 监听表格头部高度变化
useResizeObserver(tableHeaderRef, (entries) => {
  const entry = entries[0];
  if (entry) {
    // 使用 requestAnimationFrame 避免 ResizeObserver loop 警告
    requestAnimationFrame(() => {
      tableHeaderHeight.value = entry.contentRect.height;
    });
  }
});

// 分页器与表格之间的间距常量（计算属性，响应 showTableHeader 变化）
const PAGINATION_SPACING = computed(() => (props.showTableHeader ? 6 : 15));

// 使用表格高度计算 Hook（返回含分页、表头偏移的精确高度）
useTableHeight({
  showTableHeader: computed(() => props.showTableHeader),
  paginationHeight,
  tableHeaderHeight,
  paginationSpacing: PAGINATION_SPACING,
});

// 表格高度逻辑
const height = computed(() => {
  // 全屏模式下占满全屏
  if (isFullScreen.value) return "100%";
  // 空数据且非加载状态时固定高度
  if (isEmpty.value && !props.loading) return props.emptyHeight;
  // 使用传入的高度
  if (props.height) return props.height;
  // flex 布局下 .fa-table__main 已扣除分页空间，ElTable 用 100% 填满即可
  return "100%";
});

// 表头背景颜色样式
const headerCellStyle = computed(() => ({
  background: isHeaderBackground.value ? "var(--fa-glass-bg-inset)" : "transparent",
  ...(props.headerCellStyle || {}), // 合并用户传入的样式
}));

const mergedTableProps = computed(() => ({
  ...attrs,
  ...props,
  height: height.value,
  stripe: stripe.value,
  border: border.value,
  size: size.value,
  headerCellStyle: headerCellStyle.value,
  highlightCurrentRow: highlightCurrentRow.value,
  // Element Plus 默认值为 true，未显式传入时不应被 FaTable 覆盖成 false。
  selectOnIndeterminate: hasExplicitTableProp("selectOnIndeterminate")
    ? props.selectOnIndeterminate
    : undefined,
}));

interface Emits {
  (e: "retry"): void;
  (e: "pagination:size-change", val: number): void;
  (e: "pagination:current-change", val: number): void;
  (e: "update:data", val: Record<string, unknown>[]): void;
  (e: "row-order-change", val: Record<string, unknown>[]): void;
}

const emit = defineEmits<Emits>();

/** 无 data 时用固定空数组，避免 v-model 每次拿到新 [] */
const emptyDataStub = ref<Record<string, unknown>[]>([]);

const dragModel = computed({
  get() {
    const d = props.data;
    if (Array.isArray(d)) return d;
    return emptyDataStub.value;
  },
  set(val) {
    emit("update:data", val);
  },
});

const rowDragActive = computed(() => !props.disableRowDrag && isRowDrag.value);

const rowDragDisabled = computed(() => !rowDragActive.value || !!props.loading);

const onRowDragEnd = () => {
  const d = props.data;
  if (Array.isArray(d)) {
    emit("row-order-change", d as Record<string, unknown>[]);
  }
};

// 是否显示分页器
const showPagination = computed(() => !!props.pagination);

// Element Plus 在部分场景会先用 $index = -1 进行预渲染。
// 这对普通展示无影响，但会让 ElForm 错误注册出 lineList.-1.xxx 这类字段。
const shouldRenderSlotScope = (slotScope: { $index?: number }) => {
  return slotScope.$index === undefined || slotScope.$index >= 0;
};

/** Vue 3.5：useSlots() 直接调用 slot 渲染函数，模板中零 <slot> 元素 */
function renderColumnHeader(headerScope: Record<string, unknown>, col: Record<string, unknown>) {
  const slotName = (col.headerSlotName || `${col.prop}-header`) as string;
  return slots[slotName]?.({ ...headerScope, prop: col.prop, label: col.label }) ?? col.label;
}

function renderCellSlot(slotScope: Record<string, unknown>, col: Record<string, unknown>) {
  const slotName = (col.slotName || col.prop) as string;
  const row = slotScope.row as Record<string, unknown> | undefined;
  return (
    slots[slotName]?.({
      ...slotScope,
      prop: col.prop,
      value: col.prop ? row?.[col.prop as string] : undefined,
    }) ?? null
  );
}

/**
 * ElTableColumn 若存在 default 插槽且插槽产物含任意非 Comment 的 vnode（含空白文本节点），
 * 将不会执行 formatter（见 element-plus render-helper setColumnRenders）。
 * FaTable 中 ElTableColumn 与子节点之间的换行/缩进可能被编译进默认插槽，导致 formatter（如操作列里的按钮）永远不渲染。
 * 对声明了 formatter 且未使用 useSlot 的列，在此显式渲染 formatter 返回值。
 */
const renderColumnFormatter = (col: ColumnOption, row: Record<string, unknown>) => {
  if (!col.formatter) return null;
  const result = col.formatter(row as never);
  if (isVNode(result)) return result;
  if (result === null || result === undefined) return null;
  return h("span", String(result));
};

/**
 * 在 render 里调用 formatter(row) 生成 VNode；勿把 VNode 当 props 传入（克隆后会失效）。
 * 与 renderColumnFormatter 同文件定义，保证闭包一致。
 */
const TableFormatterOutlet = defineComponent({
  name: "TableFormatterOutlet",
  props: {
    column: { type: Object as PropType<ColumnOption>, required: true },
    /** 避免 prop 名 row 与插槽解构冲突 */
    record: { type: Object as PropType<Record<string, unknown>>, required: true },
  },
  setup(props) {
    return () => renderColumnFormatter(props.column, props.record);
  },
});

// 清理列属性，移除插槽相关的自定义属性，确保它们不会被 ElTableColumn 错误解释
const cleanColumnProps = (col: ColumnOption) => {
  const columnProps = { ...col };
  // 删除自定义的插槽控制属性
  delete columnProps.useHeaderSlot;
  delete columnProps.headerSlotName;
  delete columnProps.useSlot;
  delete columnProps.slotName;
  return columnProps;
};

/** 普通列：单元格已由插槽内 TableFormatterOutlet 渲染，勿再把 formatter 传给 ElTableColumn，避免与 EP 内置 renderCell 混用 */
const cleanBodyColumnProps = (col: ColumnOption) => {
  const columnProps = cleanColumnProps(col);
  delete columnProps.formatter;
  return columnProps;
};

const { scrollToTop: scrollPageToTop } = useCommon();

// 滚动表格内容到顶部，并可以联动页面滚动到顶部
const scrollToTop = () => {
  nextTick(() => {
    if (props.virtual) {
      elTableV2Ref.value?.scrollToTop(0);
    } else {
      elTableRef.value?.setScrollTop(0); // 滚动 ElTable 内部滚动条到顶部
    }
    scrollPageToTop(); // 调用公共 composable 滚动页面到顶部
  });
};

/** 对接封装分页 @pagination，保持对外仍为 size-change / current-change 事件 */
const handlePaginationEvent = (payload: { page: number; limit: number }) => {
  const p = props.pagination;
  if (!p) return;
  if (payload.limit !== p.size) {
    emit("pagination:size-change", payload.limit);
    return;
  }
  if (payload.page !== p.current) {
    emit("pagination:current-change", payload.page);
    scrollToTop();
  }
};

// 全局序号
const getGlobalIndex = (index: number) => {
  if (!props.pagination) return index + 1;
  const { current, size } = props.pagination;
  return (current - 1) * size + index + 1;
};

interface V2CellData {
  rowIndex: number;
  rowData?: Record<string, unknown>;
  [key: string]: unknown;
}

interface V2Column {
  key: string;
  dataKey?: string;
  title?: string;
  width: number;
  fixed?: TableV2Column["fixed"];
  cellRenderer?: (cellData: V2CellData) => VNode;
}

/** ElTableV2 的 cellRenderer 约定返回 VNode；字符串/数字/插槽数组在这里归一化。 */
const toCellVNode = (value: unknown): VNode => {
  if (isVNode(value)) return value;
  if (Array.isArray(value)) return createVNode(Fragment, null, value as VNodeChild[]);
  return createTextVNode(value == null ? "" : String(value));
};

const v2Columns = computed<V2Column[]>(() => {
  return props.columns
    .filter((col) => col.visible !== false)
    .map((col, index) => {
      const key = (col.prop || `col_${index}`) as string;
      const widthVal =
        typeof col.width === "number" ? col.width : parseInt(String(col.width || 160), 10) || 160;

      if (col.type === "globalIndex" || col.type === "index") {
        return {
          key: "index",
          title: col.label || t("tableExtra.indexColumn"),
          width: widthVal || 70,
          cellRenderer: (cellData: V2CellData) => {
            return toCellVNode(getGlobalIndex(cellData.rowIndex));
          },
        };
      }

      return {
        key,
        dataKey: col.prop,
        title: col.label,
        width: widthVal,
        fixed:
          col.fixed === "left" || col.fixed === true
            ? TableV2FixedDir.LEFT
            : col.fixed === "right"
              ? TableV2FixedDir.RIGHT
              : undefined,
        cellRenderer: (cellData: V2CellData) => {
          const row = cellData.rowData as Record<string, unknown>;
          const slotName = (col.slotName || col.prop) as string;
          if (col.useSlot && col.prop && slots[slotName]) {
            return toCellVNode(
              slots[slotName]!({
                ...cellData,
                row,
                prop: col.prop,
                value: row?.[col.prop],
              })
            );
          }
          if (col.formatter) {
            return toCellVNode(col.formatter(row));
          }
          return toCellVNode(col.prop ? row?.[col.prop] : undefined);
        },
      };
    });
});

// 查找并绑定表格头部元素 - 使用 VueUse 优化
const findTableHeader = () => {
  if (!props.showTableHeader) {
    tableHeaderRef.value = undefined;
    return;
  }

  const tableHeader = document.getElementById("fa-table-header");
  if (tableHeader) {
    tableHeaderRef.value = tableHeader;
  } else {
    // 如果找不到表格头部，设置为 undefined，useElementSize 会返回 0
    tableHeaderRef.value = undefined;
  }
};

watchEffect(
  () => {
    // 访问响应式数据以建立依赖追踪
    void props.data?.length; // 追踪数据变化
    const shouldShow = props.showTableHeader;

    // 只有在需要显示表格头部时才查找
    if (shouldShow) {
      nextTick(() => {
        findTableHeader();
      });
    } else {
      // 不显示时清空引用
      tableHeaderRef.value = undefined;
    }
  },
  { flush: "post" }
);

defineExpose({
  scrollToTop,
  elTableRef,
  elTableV2Ref,
});
</script>

<style lang="scss" scoped>
.fa-table {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;

  .fa-table__main {
    flex: 1;
    min-height: 0;
    padding-top: 8px;

    .fa-table__virtual-wrap {
      width: 100%;
      height: 100%;
    }

    /* VueDraggable 透传高度，确保 ElTable height: 100% 能正确解析 */
    > * {
      height: 100%;
    }
  }

  .el-table {
    height: 100%;
  }

  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }

  :deep(.el-loading-mask) {
    z-index: 100;
    background-color: var(--fa-glass-bg) !important;
    -webkit-backdrop-filter: var(--fa-glass-blur);
    backdrop-filter: var(--fa-glass-blur);
  }

  /* Loading 过渡动画 - 消失时淡出 */
  .loading-fade-leave-active {
    transition: opacity 0.3s ease-out;
  }

  .loading-fade-leave-to {
    opacity: 0;
  }

  /* 空状态垂直居中 */
  &.is-empty {
    :deep(.el-table__body-wrapper) {
      display: flex;
      align-items: center;
      justify-content: center;
    }
  }

  .pagination {
    display: flex;
    flex-shrink: 0;
    padding-top: 12px;

    :deep(.el-select) {
      width: 102px !important;
    }

    /* 分页对齐方式 */
    &.left {
      justify-content: flex-start;
    }

    &.center {
      justify-content: center;
    }

    &.right {
      justify-content: flex-end;
    }

    /* 自定义分页组件样式 */
    &.custom-pagination {
      :deep(.el-pagination) {
        .btn-prev,
        .btn-next {
          background: var(--fa-glass-bg-inset) !important;
          border: 1px solid var(--fa-glass-border);
          border-radius: 9px;
          box-shadow: var(--fa-shadow-bento);
          transition: all 0.18s ease;

          &:hover:not(.is-disabled) {
            color: var(--theme-color);
            background: var(--fa-glass-bg-elevated) !important;
            border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
            box-shadow: var(--fa-shadow-bento-hover);
            transform: translateY(-1px);
          }
        }

        li {
          box-sizing: border-box;
          font-weight: 500 !important;
          background: var(--fa-glass-bg-inset) !important;
          border: 1px solid var(--fa-glass-border);
          border-radius: 9px;
          box-shadow: var(--fa-shadow-bento);
          transition: all 0.18s ease;

          &.is-active {
            font-weight: 600;
            color: #fff !important;
            background: linear-gradient(
              135deg,
              var(--theme-color) 0%,
              color-mix(in srgb, var(--theme-color) 85%, #000) 100%
            ) !important;
            border: 1px solid var(--theme-color) !important;
            box-shadow: 0 4px 12px color-mix(in srgb, var(--theme-color) 35%, transparent);
          }

          &:hover:not(.is-disabled, .is-active) {
            color: var(--theme-color);
            background: var(--fa-glass-bg-elevated) !important;
            border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
            box-shadow: var(--fa-shadow-bento-hover);
            transform: translateY(-1px);
          }
        }
      }
    }
  }
}

/* 移动端分页 */
@media (width <= 640px) {
  :deep(.el-pagination) {
    display: flex;
    flex-wrap: wrap;
    gap: 15px 0;
    align-items: center;
    justify-content: center;
  }
}
</style>
