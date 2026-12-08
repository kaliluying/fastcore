<template>
  <div
    class="relative w-[calc(100%+10px)]"
    :style="{ height: props.height }"
    v-loading="props.loading"
  >
    <div ref="chartRef" class="h-full w-full"></div>
    <div
      v-if="isEmpty"
      class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center text-xs"
      :style="{ color: isDark ? '#555555' : '#B3B2B2' }"
    >
      <span>{{ t("tableExtra.emptyText") }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import type { LegendComponentOption, LineSeriesOption } from "echarts";
import { echarts, graphic, type EChartsOption } from "@/plugins/echarts";
import { useSettingsStore } from "@stores";
import { getCssVar, hexToRgba } from "@utils";
import { t } from "@/locales";
import type { LegendPosition, LineChartProps, LineDataItem } from "@/types/component/chart";

defineOptions({ name: "FaLineChart" });

const MENU_RESIZE_DELAYS = [50, 100, 200, 350] as const;

const props = withDefaults(defineProps<LineChartProps>(), {
  height: "16rem",
  loading: false,
  isEmpty: false,
  colors: () => [
    getCssVar("--el-color-primary-light-1"),
    "#4ABEFF",
    "#EDF2FF",
    "#14DEBA",
    "#FFAF20",
    "#FA8A6C",
  ],
  data: () => [0, 0, 0, 0, 0, 0, 0],
  xAxisData: () => [],
  lineWidth: 2.5,
  showAreaColor: false,
  smooth: true,
  symbol: "none",
  symbolSize: 6,
  showAxisLabel: true,
  showAxisLine: true,
  showSplitLine: true,
  showTooltip: true,
  showLegend: false,
  legendPosition: "bottom",
  yAxisInteger: false,
});

const { isDark, menuOpen, menuType } = storeToRefs(useSettingsStore());
const chartRef = ref<HTMLElement>();
let chart: echarts.ECharts | null = null;
let resizeTimer: number | null = null;
let resizeRaf: number | null = null;
const pendingTimers: number[] = [];

const isMultipleData = computed(
  () =>
    Array.isArray(props.data) &&
    props.data.length > 0 &&
    typeof props.data[0] === "object" &&
    "name" in props.data[0]
);

const isEmpty = computed(() => {
  if (props.isEmpty) return true;
  if (!Array.isArray(props.data) || !props.data.length) return true;
  if (isMultipleData.value) {
    return (props.data as LineDataItem[]).every(
      (item) => !item.data?.length || item.data.every((val) => val === 0)
    );
  }
  return (props.data as number[]).every((val) => val === 0);
});

const maxValue = computed(() => {
  if (isMultipleData.value) {
    return (props.data as LineDataItem[]).reduce(
      (max, item) => (item.data?.length ? Math.max(max, ...item.data) : max),
      0
    );
  }
  const single = props.data as number[];
  return single.length ? Math.max(...single) : 0;
});

const getColor = (customColor?: string, index = 0): string =>
  customColor || props.colors[index % props.colors.length] || getCssVar("--el-color-primary");

const createGradientArea = (
  color: string,
  startOpacity = 0.2,
  endOpacity = 0.02
): LineSeriesOption["areaStyle"] => ({
  color: new graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: hexToRgba(color, startOpacity).rgba },
    { offset: 1, color: hexToRgba(color, endOpacity).rgba },
  ]),
});

const getLegendOption = (position: LegendPosition): LegendComponentOption => {
  const base: LegendComponentOption = {
    textStyle: { color: isDark.value ? "#fff" : "#333" },
    itemWidth: 12,
    itemHeight: 12,
    itemGap: 20,
    icon: "roundRect",
  };
  if (position === "top") return { ...base, top: 0, left: "center", orient: "horizontal" };
  if (position === "left") return { ...base, left: 0, top: "center", orient: "vertical" };
  if (position === "right") return { ...base, right: 0, top: "center", orient: "vertical" };
  return { ...base, bottom: 0, left: "center", orient: "horizontal" };
};

const getGridOption = (showLegend: boolean, position: LegendPosition) => {
  const grid = { top: 15, right: 15, bottom: 8, left: 0 };
  if (!showLegend) return grid;
  if (position === "top") return { ...grid, top: 40 };
  if (position === "left") return { ...grid, left: 120 };
  if (position === "right") return { ...grid, right: 120 };
  return { ...grid, bottom: 40 };
};

const buildSeriesItem = (
  item: Partial<LineDataItem> & { data: number[] },
  color: string,
  areaStyle?: LineSeriesOption["areaStyle"]
): LineSeriesOption => {
  const width = item.lineWidth ?? props.lineWidth;
  return {
    name: item.name,
    data: item.data,
    type: "line",
    color,
    smooth: item.smooth ?? props.smooth,
    symbol: item.symbol ?? props.symbol,
    symbolSize: item.symbolSize ?? props.symbolSize,
    lineStyle: { width, color, type: item.dashed ? "dashed" : "solid" },
    areaStyle,
    emphasis: { focus: "series", lineStyle: { width: width + 1 } },
  };
};

const buildChartOptions = (): EChartsOption => {
  const axisColor = isDark.value ? "#444" : "#EDEDED";
  const showLegend = props.showLegend && isMultipleData.value;

  const series: LineSeriesOption[] = isMultipleData.value
    ? (props.data as LineDataItem[]).map((item, index) => {
        const color = getColor(props.colors[index], index);
        const areaStyle =
          item.areaStyle?.custom ??
          (item.areaStyle || item.showAreaColor || props.showAreaColor
            ? createGradientArea(color, item.areaStyle?.startOpacity, item.areaStyle?.endOpacity)
            : undefined);
        return buildSeriesItem(item, color, areaStyle);
      })
    : [
        buildSeriesItem(
          { data: props.data as number[] },
          getColor(props.colors[0]),
          props.showAreaColor ? createGradientArea(getColor(props.colors[0])) : undefined
        ),
      ];

  return {
    animation: true,
    animationDuration: 800,
    grid: getGridOption(showLegend, props.legendPosition),
    legend: showLegend ? getLegendOption(props.legendPosition) : undefined,
    tooltip: props.showTooltip
      ? {
          trigger: "axis",
          backgroundColor: isDark.value ? "rgba(0, 0, 0, 0.8)" : "rgba(255, 255, 255, 0.9)",
          borderColor: isDark.value ? "#333" : "#ddd",
          borderWidth: 1,
          textStyle: { color: isDark.value ? "#fff" : "#333" },
        }
      : undefined,
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: props.xAxisData,
      axisTick: { show: false },
      axisLine: { show: props.showAxisLine, lineStyle: { color: axisColor, width: 1 } },
      axisLabel: { show: props.showAxisLabel, color: "#999", fontSize: 13 },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: maxValue.value,
      minInterval: props.yAxisInteger ? 1 : undefined,
      axisLabel: { show: props.showAxisLabel, color: "#999", fontSize: 13 },
      axisLine: { show: props.showAxisLine, lineStyle: { color: axisColor, width: 1 } },
      splitLine: {
        show: props.showSplitLine,
        lineStyle: { color: axisColor, width: 1, type: "dashed" },
      },
    },
    series,
  };
};

const renderChart = () => {
  if (!chartRef.value) return;
  if (isEmpty.value) {
    chart?.clear();
    return;
  }
  if (!chart) {
    chart = echarts.init(chartRef.value);
  }
  chart.setOption(buildChartOptions(), true);
};

const handleResize = () => {
  chart?.resize();
};

const scheduleResize = () => {
  if (resizeRaf) cancelAnimationFrame(resizeRaf);
  resizeRaf = requestAnimationFrame(() => {
    handleResize();
    resizeRaf = null;
  });
};

const debouncedResize = () => {
  if (resizeTimer) clearTimeout(resizeTimer);
  resizeTimer = window.setTimeout(scheduleResize, 100);
};

const resizeAfterLayoutChange = () => {
  nextTick(scheduleResize);
  MENU_RESIZE_DELAYS.forEach((delay) => {
    pendingTimers.push(window.setTimeout(scheduleResize, delay));
  });
};

watch([() => props.data, () => props.xAxisData, () => props.colors, isDark], renderChart, {
  deep: true,
});
watch([menuOpen, menuType], resizeAfterLayoutChange);

onMounted(() => {
  renderChart();
  window.addEventListener("resize", debouncedResize);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", debouncedResize);
  if (resizeTimer) clearTimeout(resizeTimer);
  if (resizeRaf) cancelAnimationFrame(resizeRaf);
  pendingTimers.forEach((id) => clearTimeout(id));
  pendingTimers.length = 0;
  chart?.dispose();
  chart = null;
});

defineExpose({ resize: handleResize });
</script>
