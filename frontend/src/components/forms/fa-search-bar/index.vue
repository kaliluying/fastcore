<!-- 表格搜索组件 -->
<!-- 支持常用表单组件、自定义组件、插槽、校验、隐藏表单项 -->
<!-- 写法同 ElementPlus 官方文档组件，把属性写在 props 里面就可以了 -->
<template>
  <section class="fa-search-bar fa-card-xs" :class="{ 'is-expanded': isExpanded }">
    <ElForm
      ref="formRef"
      :model="modelValue"
      :label-position="labelPosition"
      v-bind="{ ...$attrs }"
    >
      <ElRow :gutter="gutter">
        <ElCol
          v-for="item in visibleFormItems"
          :key="item.key"
          :xs="getColSpan(item.span, 'xs')"
          :sm="getColSpan(item.span, 'sm')"
          :md="getColSpan(item.span, 'md')"
          :lg="getColSpan(item.span, 'lg')"
          :xl="getColSpan(item.span, 'xl')"
        >
          <ElFormItem
            :prop="item.key"
            :label-width="item.label ? item.labelWidth || labelWidth : undefined"
          >
            <template #label v-if="item.label">
              <component v-if="typeof item.label !== 'string'" :is="item.label" />
              <span v-else>{{ item.label }}</span>
            </template>
            <!-- 创建人插槽 -->
            <template v-if="item.key === 'created_id' && !$slots.created_id">
              <div class="w-full min-w-0">
                <FaUserTableSelect
                  :model-value="
                    typeof modelValue?.created_id === 'number' ? modelValue.created_id : undefined
                  "
                  @update:model-value="(v: number | undefined) => patchAuditField('created_id', v)"
                  @confirm-click="emitImmediateSearch"
                  @clear-click="emitImmediateSearch"
                />
              </div>
            </template>
            <!-- 更新人插槽 -->
            <template v-else-if="item.key === 'updated_id' && !$slots.updated_id">
              <div class="w-full min-w-0">
                <FaUserTableSelect
                  :model-value="
                    typeof modelValue?.updated_id === 'number' ? modelValue.updated_id : undefined
                  "
                  @update:model-value="(v: number | undefined) => patchAuditField('updated_id', v)"
                  @confirm-click="emitImmediateSearch"
                  @clear-click="emitImmediateSearch"
                />
              </div>
            </template>
            <template v-else>
              <slot :name="item.key" :item="item" :modelValue="modelValue">
                <component
                  :is="getComponent(item)"
                  :model-value="getFieldValue(item.key)"
                  @update:model-value="setFieldValue(item.key, $event)"
                  v-bind="getProps(item)"
                >
                  <!-- 下拉选择 -->
                  <template v-if="item.type === 'select' && item.options">
                    <ElOption v-for="option in item.options" v-bind="option" :key="option.value" />
                  </template>

                  <!-- 复选框组 -->
                  <template v-if="item.type === 'checkboxgroup' && item.options">
                    <ElCheckbox
                      v-for="option in item.options"
                      v-bind="option"
                      :key="option.value"
                    />
                  </template>

                  <!-- 单选框组 -->
                  <template v-if="item.type === 'radiogroup' && item.options">
                    <ElRadio v-for="option in item.options" v-bind="option" :key="option.value" />
                  </template>

                  <!-- 动态插槽支持 -->
                  <template
                    v-for="(slotFn, slotName) in getSlots(item)"
                    :key="slotName"
                    #[slotName]
                  >
                    <component :is="slotFn" />
                  </template>
                </component>
              </slot>
            </template>
          </ElFormItem>
        </ElCol>
        <ElCol :xs="24" :sm="24" :md="span" :lg="span" :xl="span" class="action-column">
          <div class="action-buttons-wrapper" :style="actionButtonsStyle">
            <div class="form-buttons">
              <ElButton v-if="showReset" class="reset-button" @click="handleReset" v-ripple>
                <template #icon>
                  <Refresh />
                </template>
                {{ t("table.searchBar.reset") }}
              </ElButton>
              <ElButton
                v-if="showSearch"
                type="primary"
                class="search-button"
                @click="handleSearch"
                v-ripple
                :disabled="disabledSearch"
              >
                <template #icon>
                  <Search />
                </template>
                {{ t("table.searchBar.search") }}
              </ElButton>
            </div>
            <button
              v-if="shouldShowExpandToggle"
              type="button"
              class="filter-toggle"
              :aria-expanded="isExpanded"
              @click="toggleExpand"
            >
              <span>{{ expandToggleText }}</span>
              <div class="icon-wrapper">
                <ElIcon>
                  <ArrowUpBold v-if="isExpanded" />
                  <ArrowDownBold v-else />
                </ElIcon>
              </div>
            </button>
          </div>
        </ElCol>
      </ElRow>
    </ElForm>
  </section>
</template>

<script setup lang="ts">
import { ArrowUpBold, ArrowDownBold, Refresh, Search } from "@element-plus/icons-vue";
import { useWindowSize } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { toRaw, type Component, type VNodeChild } from "vue";
import FaDatePicker from "@/components/forms/fa-search-bar/FaDatePicker.vue";
import FaUserTableSelect from "./FaUserTableSelect.vue";
import {
  getAuditSearchFormItems,
  type GetAuditSearchFormItemsOptions,
} from "./auditSearchFormItems";
import {
  ElCascader,
  ElCheckbox,
  ElCheckboxGroup,
  ElInput,
  ElInputTag,
  ElInputNumber,
  ElRadioGroup,
  ElRate,
  ElSelect,
  ElSlider,
  ElSwitch,
  ElTimePicker,
  ElTimeSelect,
  ElTreeSelect,
  type FormInstance,
} from "element-plus";
import { calculateResponsiveSpan, type ResponsiveBreakpoint } from "@utils/form";

defineOptions({ name: "FaSearchBar" });

const componentMap = {
  input: ElInput, // 输入框
  inputTag: ElInputTag, // 标签输入框
  number: ElInputNumber, // 数字输入框
  select: ElSelect, // 选择器
  switch: ElSwitch, // 开关
  checkbox: ElCheckbox, // 复选框
  checkboxgroup: ElCheckboxGroup, // 复选框组
  radiogroup: ElRadioGroup, // 单选框组
  date: FaDatePicker, // 日期选择器
  daterange: FaDatePicker, // 日期范围选择器
  datetime: FaDatePicker, // 日期时间选择器
  datetimerange: FaDatePicker, // 日期时间范围选择器
  rate: ElRate, // 评分
  slider: ElSlider, // 滑块
  cascader: ElCascader, // 级联选择器
  timepicker: ElTimePicker, // 时间选择器
  timeselect: ElTimeSelect, // 时间选择
  treeselect: ElTreeSelect, // 树选择器
};

const { width } = useWindowSize();
const { t } = useI18n();
const isMobile = computed(() => width.value < 500);

const formInstance = useTemplateRef<FormInstance>("formRef");

/** 表单项配置 */
export interface SearchFormItem {
  /** 表单项的唯一标识 */
  key: string;
  /** 表单项的标签文本或自定义渲染函数 */
  label: string | (() => VNode) | Component;
  /** 表单项标签的宽度，会覆盖 Form 的 labelWidth */
  labelWidth?: string | number;
  /** 表单项类型，支持预定义的组件类型 */
  type?: keyof typeof componentMap | string;
  /** 自定义渲染函数或组件，用于渲染自定义组件（优先级高于 type） */
  render?: (() => VNode) | Component;
  /** 是否隐藏该表单项 */
  hidden?: boolean;
  /** 是否仅在展开状态下显示（用于审计字段等次要字段） */
  expandOnly?: boolean;
  /** 表单项占据的列宽，基于24格栅格系统 */
  span?: number;
  /** 选项数据，用于 select、checkbox-group、radio-group 等 */
  options?: Array<{ label?: string; value: string | number; [key: string]: unknown }>;
  /** 传递给表单项组件的属性 */
  props?: Record<string, unknown>;
  /** 表单项的插槽配置 */
  slots?: Record<string, (() => VNodeChild) | undefined>;
  /** 表单项的占位符文本 */
  placeholder?: string;
  /** 更多属性配置请参考 ElementPlus 官方文档 */
}

// 表单配置
interface Props {
  /** 表单数据 */
  items: SearchFormItem[];
  /** 每列的宽度（基于 24 格布局） */
  span?: number;
  /** 表单控件间隙 */
  gutter?: number;
  /** 展开/收起 */
  isExpand?: boolean;
  /** 默认是否展开（仅在 showExpand 为 true 且 isExpand 为 false 时生效） */
  defaultExpanded?: boolean;
  /** 表单域标签的位置 */
  labelPosition?: "left" | "right" | "top";
  /** 文字宽度 */
  labelWidth?: string | number;
  /** 是否需要展示，收起 */
  showExpand?: boolean;
  /** 按钮靠左对齐限制（表单项小于等于该值时） */
  buttonLeftLimit?: number;
  /** 是否显示重置按钮 */
  showReset?: boolean;
  /** 是否显示搜索按钮 */
  showSearch?: boolean;
  /** 是否禁用搜索按钮 */
  disabledSearch?: boolean;
  /** 搜索时是否清洗空值 */
  sanitizeOutput?: Partial<SanitizeOutputOptions>;
  /** 是否自动追加审计四字段（创建人/更新人/创建时间/更新时间） */
  includeAudit?: boolean;
  /** 传给 getAuditSearchFormItems 的选项 */
  auditItemOptions?: GetAuditSearchFormItemsOptions;
}

interface SanitizeOutputOptions {
  /** 移除空字符串 */
  removeEmptyString: boolean;
  /** 移除空数组 */
  removeEmptyArray: boolean;
  /** 移除清洗后为空的对象 */
  removeEmptyObject: boolean;
  /** 移除空富文本占位内容，如 <p><br></p> */
  removeEmptyRichText: boolean;
  /** 保留数字 0 这类有效筛选值 */
  keepZero: boolean;
  /** 保留 false 这类有效筛选值 */
  keepFalse: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  items: () => [],
  span: 6,
  gutter: 12,
  isExpand: false,
  labelPosition: "right",
  labelWidth: "70px",
  showExpand: true,
  defaultExpanded: false,
  buttonLeftLimit: 0,
  showReset: true,
  showSearch: true,
  disabledSearch: false,
  sanitizeOutput: () => ({}),
  includeAudit: false,
});

interface Emits {
  reset: [];
  search: [Record<string, unknown>];
}

const emit = defineEmits<Emits>();

const modelValue = defineModel<Record<string, unknown>>({ default: () => ({}) });
const initialModelValue = ref<Record<string, unknown>>({});

// 审计字段配置
const auditItems = computed(() => getAuditSearchFormItems(props.auditItemOptions));

// 合并业务字段和审计字段
const mergedItems = computed(() => {
  if (!props.includeAudit) return props.items;
  return [...props.items, ...auditItems.value];
});

// 保存组件初始化时的表单快照，用于 reset 时恢复默认筛选条件。
const cloneModelValue = (value: Record<string, unknown> | undefined) => {
  if (!value) return {};

  const deepClone = (source: unknown): unknown => {
    if (Array.isArray(source)) {
      return source.map((item) => deepClone(item));
    }

    if (source && typeof source === "object") {
      const rawSource = toRaw(source);
      return Object.keys(rawSource).reduce<Record<string, unknown>>((accumulator, key) => {
        accumulator[key] = deepClone((rawSource as Record<string, unknown>)[key]);
        return accumulator;
      }, {});
    }

    return source;
  };

  return deepClone(toRaw(value)) as Record<string, unknown>;
};

initialModelValue.value = cloneModelValue(modelValue.value);

/**
 * 是否展开状态
 */
const isExpanded = ref(props.defaultExpanded);

const rootProps = ["label", "labelWidth", "key", "type", "hidden", "span", "slots"];
// 搜索参数默认更激进地去掉空值，减少无效 query 参数。
const sanitizeOutputOptions = computed<SanitizeOutputOptions>(() => ({
  removeEmptyString: true,
  removeEmptyArray: true,
  removeEmptyObject: true,
  removeEmptyRichText: true,
  keepZero: true,
  keepFalse: true,
  ...props.sanitizeOutput,
}));

const getProps = (item: SearchFormItem) => {
  if (item.props) return item.props;
  const props = { ...item };
  rootProps.forEach((key) => delete (props as Record<string, unknown>)[key]);
  return props;
};

// 获取插槽
const getSlots = (item: SearchFormItem) => {
  if (!item.slots) return {};
  const validSlots: Record<string, () => VNodeChild> = {};
  Object.entries(item.slots).forEach(([key, slotFn]) => {
    if (slotFn) {
      validSlots[key] = slotFn;
    }
  });
  return validSlots;
};

/**
 * 获取列宽 span 值
 * 根据屏幕尺寸智能降级，避免小屏幕上表单项被压缩过小
 */
const getColSpan = (itemSpan: number | undefined, breakpoint: ResponsiveBreakpoint): number => {
  return calculateResponsiveSpan(itemSpan, span.value, breakpoint);
};

// 搜索表单清空输入时不保留空字符串，避免后续请求携带空字段。
const normalizeFieldValue = (value: unknown) => {
  return value === "" ? undefined : value;
};

const getFieldValue = (key: string) => modelValue.value[key];

const setFieldValue = (key: string, value: unknown) => {
  const normalizedValue = normalizeFieldValue(value);

  if (normalizedValue === undefined) {
    delete modelValue.value[key];
    return;
  }

  modelValue.value[key] = normalizedValue;
};

const isRichTextEmpty = (value: string) => {
  if (/<(img|video|audio|iframe|embed|object)\b/i.test(value)) {
    return false;
  }

  // 去掉编辑器常见占位标签后再判断是否还有实际内容。
  return (
    value
      .replace(/&nbsp;/gi, "")
      .replace(/<br\s*\/?>/gi, "")
      .replace(/<[^>]*>/g, "")
      .trim() === ""
  );
};

// 搜索时按配置清洗空值，但保留 0 和 false 这类有效筛选条件。
const sanitizeOutputValue = (value: unknown): unknown => {
  const options = sanitizeOutputOptions.value;

  if (Array.isArray(value)) {
    const sanitizedArray = value
      .map((item) => sanitizeOutputValue(item))
      .filter((item) => item !== undefined);
    return sanitizedArray.length === 0 && options.removeEmptyArray ? undefined : sanitizedArray;
  }

  if (value && typeof value === "object") {
    const rawValue = toRaw(value);
    const sanitizedObject = Object.entries(rawValue).reduce<Record<string, unknown>>(
      (accumulator, [key, item]) => {
        const sanitizedItem = sanitizeOutputValue(item);
        if (sanitizedItem !== undefined) {
          accumulator[key] = sanitizedItem;
        }
        return accumulator;
      },
      {}
    );
    return Object.keys(sanitizedObject).length === 0 && options.removeEmptyObject
      ? undefined
      : sanitizedObject;
  }

  if (typeof value === "string") {
    if (options.removeEmptyString && value.trim() === "") {
      return undefined;
    }
    if (options.removeEmptyRichText && isRichTextEmpty(value)) {
      return undefined;
    }
    return value;
  }

  if (value === 0) {
    return options.keepZero ? value : undefined;
  }

  if (value === false) {
    return options.keepFalse ? value : undefined;
  }

  return value ?? undefined;
};

const getSanitizedOutput = () => {
  return (sanitizeOutputValue(cloneModelValue(modelValue.value)) || {}) as Record<string, unknown>;
};

// 组件
const getComponent = (item: SearchFormItem) => {
  // 优先使用 render 函数或组件渲染自定义组件
  if (item.render) {
    return item.render;
  }
  // 使用 type 获取预定义组件
  const { type } = item;
  return componentMap[type as keyof typeof componentMap] || componentMap["input"];
};

/**
 * 更新审计字段并立即触发搜索
 */
const patchAuditField = (key: "created_id" | "updated_id", val: number | undefined) => {
  modelValue.value = { ...modelValue.value, [key]: val };
};

const emitImmediateSearch = () => {
  emit("search", getSanitizedOutput());
};

/**
 * 可见的表单项
 */
const visibleFormItems = computed(() => {
  const filteredItems = mergedItems.value.filter((item) => !item.hidden);
  const shouldShowLess = !props.isExpand && !isExpanded.value;
  if (shouldShowLess) {
    const maxItemsPerRow = Math.floor(24 / props.span) - 1;
    // 收起时：只显示非 expandOnly 的字段，且不超过最大数量
    const nonExpandOnlyItems = filteredItems.filter((item) => !item.expandOnly);
    return nonExpandOnlyItems.slice(0, maxItemsPerRow);
  }
  // 展开时：显示所有字段
  return filteredItems;
});

/**
 * 非隐藏表单项总数（包含审计字段）
 */
const visibleItemCount = computed(() => mergedItems.value.filter((item) => !item.hidden).length);

/**
 * 是否应该显示展开/收起按钮
 * 当合并后的总字段数超过一行可展示数量时显示展开按钮
 */
const shouldShowExpandToggle = computed(() => {
  return (
    !props.isExpand && props.showExpand && visibleItemCount.value > Math.floor(24 / props.span) - 1
  );
});

/**
 * 展开/收起按钮文本
 */
const expandToggleText = computed(() => {
  return isExpanded.value ? t("table.searchBar.collapse") : t("table.searchBar.expand");
});

/**
 * 操作按钮样式
 */
const actionButtonsStyle = computed(() => ({
  "justify-content": isMobile.value
    ? "flex-end"
    : props.items.filter((item) => !item.hidden).length <= props.buttonLeftLimit
      ? "flex-start"
      : "flex-end",
}));

/**
 * 切换展开/收起状态
 */
const toggleExpand = () => {
  isExpanded.value = !isExpanded.value;
};

/**
 * 处理重置事件
 */
const handleReset = () => {
  // 重置表单字段（UI 层）
  formInstance.value?.resetFields();

  // 恢复初始表单值，保留默认搜索条件而不是简单清空。
  Object.keys(modelValue.value).forEach((key) => {
    delete modelValue.value[key];
  });
  Object.assign(modelValue.value, cloneModelValue(initialModelValue.value));

  // 触发 reset 事件
  emit("reset");
};

/**
 * 处理搜索事件
 */
const handleSearch = () => {
  // 对外只抛出清洗后的查询参数，避免接口收到空数组/空字符串。
  emit("search", getSanitizedOutput());
};

defineExpose({
  ref: formInstance,
  validate: (...args: Parameters<FormInstance["validate"]>) =>
    formInstance.value?.validate(...args),
  reset: handleReset,
  // 允许外部在手动组装请求前直接读取清洗后的参数。
  getOutput: getSanitizedOutput,
});

// 解构 props 以便在模板中直接使用
const { span, gutter, labelPosition, labelWidth } = toRefs(props);
</script>

<style lang="scss" scoped>
.fa-search-bar {
  position: relative;
  padding: 20px 20px 8px;
  overflow: hidden;
  background: var(--fa-glass-bg);
  border: 1px solid var(--fa-glass-border);
  border-radius: var(--fa-radius-bento);
  box-shadow: var(--fa-shadow-bento);
  -webkit-backdrop-filter: var(--fa-glass-blur);
  backdrop-filter: var(--fa-glass-blur);
  transition:
    border-color var(--fa-motion-control) ease,
    box-shadow var(--fa-motion-control) ease;

  &:hover {
    border-color: color-mix(in srgb, var(--theme-color) 20%, var(--fa-glass-border));
  }

  :deep(.el-form-item) {
    margin-bottom: 14px;
  }

  :deep(.el-form-item__label) {
    padding-right: 10px;
    font-size: 13px;
    font-weight: 500;
    color: var(--el-text-color-secondary);
  }

  :deep(.el-input__wrapper),
  :deep(.el-select__wrapper) {
    background: var(--fa-glass-bg-inset) !important;
    border: 1px solid var(--fa-glass-border) !important;
    border-radius: var(--fa-radius-control) !important;
    box-shadow: none !important;
    transition:
      border-color var(--fa-motion-control) ease,
      box-shadow var(--fa-motion-control) ease;

    &:hover {
      border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border)) !important;
    }

    &.is-focus,
    &.is-focused {
      border-color: var(--theme-color) !important;
      box-shadow: var(--fa-focus-ring) !important;
    }
  }

  .action-column {
    flex: 1;
    max-width: 100%;

    .action-buttons-wrapper {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      justify-content: flex-end;
      margin-bottom: 14px;
    }

    .form-buttons {
      display: flex;
      gap: 8px;

      .reset-button {
        background: var(--fa-glass-bg-elevated);
        border: 1px solid var(--fa-glass-border);
        border-radius: var(--fa-radius-control);
        box-shadow: var(--fa-shadow-bento);
        transition:
          background-color 0.18s ease,
          border-color 0.18s ease,
          color 0.18s ease,
          box-shadow 0.18s ease,
          transform 0.18s ease;

        &:hover {
          color: var(--theme-color);
          background: var(--fa-hover-color);
          border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
          box-shadow: var(--fa-shadow-bento-hover);
          transform: translateY(-1px);
        }
      }

      .search-button {
        min-width: 88px;
        background: linear-gradient(
          135deg,
          var(--theme-color) 0%,
          color-mix(in srgb, var(--theme-color) 85%, #000) 100%
        );
        border: 0;
        border-radius: var(--fa-radius-control);
        box-shadow: 0 4px 14px color-mix(in srgb, var(--theme-color) 28%, transparent);
        transition:
          background-color 0.18s ease,
          box-shadow 0.18s ease,
          transform 0.18s ease;

        &:hover {
          background: linear-gradient(
            135deg,
            var(--el-color-primary-dark-2) 0%,
            var(--theme-color) 100%
          );
          box-shadow: 0 6px 18px color-mix(in srgb, var(--theme-color) 40%, transparent);
          transform: translateY(-1px);
        }

        &:active {
          transform: scale(0.97);
        }
      }
    }

    .filter-toggle {
      display: flex;
      align-items: center;
      height: 32px;
      padding: 0 12px;
      font-size: 13px;
      line-height: 32px;
      color: var(--el-text-color-secondary);
      cursor: pointer;
      background: var(--fa-glass-bg-inset);
      border: 1px solid var(--fa-glass-border);
      border-radius: var(--fa-radius-control);
      box-shadow: var(--fa-shadow-bento);
      transition:
        background-color 0.18s ease,
        border-color 0.18s ease,
        color 0.18s ease,
        box-shadow 0.18s ease,
        transform 0.18s ease;

      &:hover {
        color: var(--el-color-primary);
        background: var(--fa-glass-bg-elevated);
        border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
        box-shadow: var(--fa-shadow-bento-hover);
        transform: translateY(-1px);
      }

      &:focus-visible {
        outline: 2px solid var(--el-color-primary);
        outline-offset: 2px;
      }

      span {
        user-select: none;
      }

      .icon-wrapper {
        display: flex;
        align-items: center;
        margin-left: 4px;
        font-size: 14px;
        transition: transform 0.2s ease;
      }
    }
  }
}

// 响应式优化
@media (width <= 768px) {
  .fa-search-bar {
    padding: 16px 16px 8px;

    .action-column {
      .action-buttons-wrapper {
        flex-direction: column;
        gap: 8px;
        align-items: stretch;

        .form-buttons {
          justify-content: center;
        }

        .filter-toggle {
          justify-content: center;
          min-height: 44px;
          margin-left: 0;
        }
      }
    }
  }
}
</style>
