<!-- 封装日期选择器，支持所有 ElDatePicker 类型，带快捷选项 -->
<template>
  <div class="custom-date-picker">
    <ElDatePicker
      :model-value="modelValue"
      :type="pickerType"
      :format="pickerFormat"
      :value-format="pickerFormat"
      :range-separator="resolvedRangeSeparator"
      :start-placeholder="resolvedStartPlaceholder"
      :end-placeholder="resolvedEndPlaceholder"
      :shortcuts="isRangeType ? shortcuts : undefined"
      v-bind="$attrs"
      @update:model-value="(val) => emit('update:model-value', val)"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { DatePickerProps } from "element-plus";
import { DATE_FORMAT, DATE_TIME_FORMAT } from "@/utils/common";
import { t } from "@/locales";

type DatePickerType =
  | "year"
  | "month"
  | "date"
  | "dates"
  | "week"
  | "datetime"
  | "datetimerange"
  | "daterange"
  | "monthrange";

defineOptions({ name: "FaDatePicker" });

interface Props {
  modelValue?: DatePickerProps["modelValue"];
  type?: DatePickerType;
  format?: string;
  rangeSeparator?: string;
  startPlaceholder?: string;
  endPlaceholder?: string;
}

const props = withDefaults(defineProps<Props>(), {
  type: "datetimerange",
});

const resolvedRangeSeparator = computed(
  () => props.rangeSeparator ?? t("datePicker.rangeSeparator")
);
const resolvedStartPlaceholder = computed(
  () => props.startPlaceholder ?? t("datePicker.startPlaceholder")
);
const resolvedEndPlaceholder = computed(
  () => props.endPlaceholder ?? t("datePicker.endPlaceholder")
);

interface Emits {
  (e: "update:model-value", value: DatePickerProps["modelValue"]): void;
}

const emit = defineEmits<Emits>();

/** 是否为范围选择模式 */
const isRangeType = computed(() => {
  return ["datetimerange", "daterange", "monthrange"].includes(props.type);
});

/** 根据 type 推导默认格式 */
const pickerFormat = computed(() => {
  if (props.format) return props.format;
  switch (props.type) {
    case "datetime":
    case "datetimerange":
      return DATE_TIME_FORMAT;
    case "date":
    case "daterange":
      return DATE_FORMAT;
    case "month":
    case "monthrange":
      return "YYYY-MM";
    case "year":
      return "YYYY";
    case "week":
      return "YYYY-wo";
    default:
      return DATE_FORMAT;
  }
});

const pickerType = computed(() => props.type);

/** 快捷选项（仅范围选择器展示） */
const shortcuts = computed(() => [
  {
    text: t("datePicker.last1Day"),
    value: () => {
      const end = new Date();
      const start = new Date();
      start.setTime(start.getTime() - 3600 * 1000 * 24);
      return [start, end];
    },
  },
  {
    text: t("datePicker.last3Days"),
    value: () => {
      const end = new Date();
      const start = new Date();
      start.setTime(start.getTime() - 3600 * 1000 * 24 * 3);
      return [start, end];
    },
  },
  {
    text: t("datePicker.last7Days"),
    value: () => {
      const end = new Date();
      const start = new Date();
      start.setTime(start.getTime() - 3600 * 1000 * 24 * 7);
      return [start, end];
    },
  },
  {
    text: t("datePicker.last30Days"),
    value: () => {
      const end = new Date();
      const start = new Date();
      start.setTime(start.getTime() - 3600 * 1000 * 24 * 30);
      return [start, end];
    },
  },
  {
    text: t("datePicker.last90Days"),
    value: () => {
      const end = new Date();
      const start = new Date();
      start.setTime(start.getTime() - 3600 * 1000 * 24 * 90);
      return [start, end];
    },
  },
]);
</script>

<style lang="scss" scoped>
.custom-date-picker {
  width: 100%;
}
</style>
