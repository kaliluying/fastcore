/**
 * 表格列 status 快捷配置工具。
 */
import { h } from "vue";
import StatusTag from "@/components/others/fa-status-tag/index.vue";
import type { ColumnOption, StatusColumnConfig } from "@/types/component";

/** ElTag 支持的 type */
export type StatusType = "primary" | "success" | "warning" | "danger" | "info";

/** 单个状态配置 */
export interface StatusItem {
  /** ElTag 类型 */
  type: StatusType;
  /** 显示文本 */
  text: string;
  /** 可选：size（默认 "default"） */
  size?: "large" | "default" | "small";
  /** 可选：主题效果（effect）（默认 "light"） */
  effect?: "light" | "dark" | "plain";
}

/** 状态映射：value -> StatusItem */
export type StatusMap = Record<string | number, StatusItem>;

/**
 * 把 ColumnOption.status 快捷配置转换为 formatter。
 *
 * 用法（在 columnsFactory 里包一层）：
 *   columnsFactory: () => resolveStatusColumns(() => [
 *     { prop: "status", label: "状态", width: 88, status: { 0: { type: "success", text: "启用" }, 1: { type: "danger", text: "停用" } } },
 *   ])
 *
 * 行为：
 * - 已有 formatter 的列：保留 formatter（用户显式优先）
 * - 有 status 但无 formatter：根据 prop 从 row 取值并渲染 StatusTag
 * - 无 status 的列：原样返回
 */
export function resolveStatusColumns<T = Record<string, unknown>>(
  factory: () => ColumnOption<T>[]
): () => ColumnOption<T>[] {
  return () => {
    const cols = factory();
    return cols.map((col) => {
      if (!col.status || col.formatter) return col;
      const map: StatusColumnConfig = col.status;
      return {
        ...col,
        formatter: (row: T) => {
          const rawValue = col.prop ? (row as Record<string, unknown>)[col.prop] : row;
          // boolean 值转换为字符串键进行查找
          const value = typeof rawValue === "boolean" ? String(rawValue) : rawValue;
          const item = map[value as string | number] ?? { type: "info" as const, text: "—" };
          return h(StatusTag, {
            type: item.type,
            label: item.text,
            size: item.size,
            effect: item.effect,
          });
        },
        status: undefined,
      };
    });
  };
}
