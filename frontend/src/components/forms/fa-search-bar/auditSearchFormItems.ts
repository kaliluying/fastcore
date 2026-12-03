import type { SearchFormItem } from "./index.vue";
import { DATE_TIME_FORMAT } from "@/utils/common";
import { t } from "@/locales";

/** 与创建/更新人、时间范围配套的后端查询字段（可与其他业务条件组合） */
export type AuditSearchFormParams = {
  created_id?: number | null;
  updated_id?: number | null;
  created_time?: string[];
  updated_time?: string[];
};

export interface GetAuditSearchFormItemsOptions {
  /** 栅格列宽，与 FaSearchBar `span` 一致时建议传相同值，默认 6 */
  span?: number;
  createdByLabel?: string;
  updatedByLabel?: string;
  createdTimeLabel?: string;
  updatedTimeLabel?: string;
  createdByPlaceholder?: string;
  updatedByPlaceholder?: string;
  /** 日期时间范围 valueFormat，默认 YYYY-MM-DD HH:mm:ss */
  valueFormat?: string;
  rangeSeparator?: string;
  startPlaceholder?: string;
  endPlaceholder?: string;
  /** 是否显示创建人字段，默认 true */
  showCreatedBy?: boolean;
  /** 是否显示更新人字段，默认 true */
  showUpdatedBy?: boolean;
  /** 是否显示创建时间字段，默认 true */
  showCreatedTime?: boolean;
  /** 是否显示更新时间字段，默认 true */
  showUpdatedTime?: boolean;
}

/**
 * 常见「创建人 / 更新人 / 创建时间 / 更新时间」搜索项，供 FaSearchBar `items` 使用。
 * 当 FaSearchBar 设置 `includeAudit` 为 true 时，会自动追加这些字段。
 * 创建人、更新人插槽由 FaSearchBar 内置提供，也可通过 `#created_id`、`#updated_id` 覆盖。
 */
export function getAuditSearchFormItems(
  options?: GetAuditSearchFormItemsOptions
): SearchFormItem[] {
  const span = options?.span ?? 6;
  const valueFormat = options?.valueFormat ?? DATE_TIME_FORMAT;
  const rangeSep = options?.rangeSeparator ?? t("auditSearch.rangeSeparator");
  const sp = options?.startPlaceholder ?? t("auditSearch.startPlaceholder");
  const ep = options?.endPlaceholder ?? t("auditSearch.endPlaceholder");
  const showCreatedBy = options?.showCreatedBy ?? true;
  const showUpdatedBy = options?.showUpdatedBy ?? true;
  const showCreatedTime = options?.showCreatedTime ?? true;
  const showUpdatedTime = options?.showUpdatedTime ?? true;

  const fieldMap: Record<string, SearchFormItem> = {
    created_id: {
      label: options?.createdByLabel ?? t("auditSearch.createdByLabel"),
      key: "created_id",
      type: "input",
      props: {
        placeholder: options?.createdByPlaceholder ?? t("auditSearch.createdByPlaceholder"),
        style: { width: "100%" },
      },
      span,
      expandOnly: true, // 标记为展开专属字段
    },
    updated_id: {
      label: options?.updatedByLabel ?? t("auditSearch.updatedByLabel"),
      key: "updated_id",
      type: "input",
      props: {
        placeholder: options?.updatedByPlaceholder ?? t("auditSearch.updatedByPlaceholder"),
        style: { width: "100%" },
      },
      span,
      expandOnly: true, // 标记为展开专属字段
    },
    created_time: {
      label: options?.createdTimeLabel ?? t("auditSearch.createdTimeLabel"),
      key: "created_time",
      type: "datetimerange",
      props: {
        style: { width: "100%" },
        type: "datetimerange",
        rangeSeparator: rangeSep,
        startPlaceholder: sp,
        endPlaceholder: ep,
        valueFormat,
      },
      span,
      expandOnly: true, // 标记为展开专属字段
    },
    updated_time: {
      label: options?.updatedTimeLabel ?? t("auditSearch.updatedTimeLabel"),
      key: "updated_time",
      type: "datetimerange",
      props: {
        style: { width: "100%" },
        type: "datetimerange",
        rangeSeparator: rangeSep,
        startPlaceholder: sp,
        endPlaceholder: ep,
        valueFormat,
      },
      span,
      expandOnly: true, // 标记为展开专属字段
    },
  };

  const fieldOrder: string[] = [];
  if (showCreatedBy) fieldOrder.push("created_id");
  if (showUpdatedBy) fieldOrder.push("updated_id");
  if (showCreatedTime) fieldOrder.push("created_time");
  if (showUpdatedTime) fieldOrder.push("updated_time");

  return fieldOrder
    .map((key) => fieldMap[key])
    .filter((item): item is SearchFormItem => Boolean(item));
}
