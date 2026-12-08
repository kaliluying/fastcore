import type { LineSeriesOption } from "echarts";

export type LegendPosition = "bottom" | "top" | "left" | "right";

export type SymbolType =
  "circle" | "rect" | "roundRect" | "triangle" | "diamond" | "pin" | "arrow" | "none";

export interface LineDataItem {
  name: string;
  data: number[];
  lineWidth?: number;
  showAreaColor?: boolean;
  areaStyle?: {
    startOpacity?: number;
    endOpacity?: number;
    custom?: LineSeriesOption["areaStyle"];
  };
  smooth?: boolean;
  dashed?: boolean;
  symbol?: SymbolType;
  symbolSize?: number;
}

export interface LineChartProps {
  height?: string;
  loading?: boolean;
  isEmpty?: boolean;
  colors?: string[];
  showAxisLabel?: boolean;
  showAxisLine?: boolean;
  showSplitLine?: boolean;
  showTooltip?: boolean;
  showLegend?: boolean;
  legendPosition?: LegendPosition;
  data: number[] | LineDataItem[];
  xAxisData?: string[];
  lineWidth?: number;
  showAreaColor?: boolean;
  smooth?: boolean;
  symbol?: SymbolType;
  symbolSize?: number;
  yAxisInteger?: boolean;
}
