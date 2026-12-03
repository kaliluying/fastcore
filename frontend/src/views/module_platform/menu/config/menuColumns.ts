import { h } from "vue";
import type { MenuTable } from "@/api/module_platform/menu";
import { MenuTypeEnum } from "@/enums/system/menu.enum";
import { useAuth } from "@/hooks/core/useAuth";
import { useTableColumns } from "@/hooks/core/useTableColumns";
import { renderTableOperationCell, resolveStatusColumns } from "@utils";
import type { TableOperationAction } from "@utils";
import FaMenuRouteIcon from "@/components/others/fa-menu-route-icon/index.vue";
import { t } from "@/locales";

export interface MenuRowActionContext {
  onAdd?: (row: MenuTable) => void;
  onDetail: (id: number) => void;
  onEdit: (id: number) => void;
  onDelete: (id: number) => void;
}

/**
 * 生成单行可用的操作按钮，并按权限过滤。
 *
 * @param row 当前行数据。
 * @param ctx 页面提供的按钮回调。
 * @returns 通过权限过滤后的操作按钮列表。
 */
export function buildMenuRowActions(
  row: MenuTable,
  ctx: MenuRowActionContext,
  hasAuth: (perm: string) => boolean
): TableOperationAction[] {
  const actions: TableOperationAction[] = [];
  if (ctx.onAdd && (row.type === MenuTypeEnum.CATALOG || row.type === MenuTypeEnum.MENU)) {
    actions.push({
      key: "add",
      label: t("system.crud.add"),
      artType: "add",
      perm: "module_platform:menu:create",
      run: () => ctx.onAdd!(row),
    });
  }
  actions.push(
    {
      key: "detail",
      label: t("system.crud.detail"),
      artType: "view",
      perm: "module_platform:menu:detail",
      run: () => ctx.onDetail(row.id!),
    },
    {
      key: "edit",
      label: t("system.crud.edit"),
      artType: "edit",
      perm: "module_platform:menu:update",
      run: () => ctx.onEdit(row.id!),
    },
    {
      key: "delete",
      label: t("system.crud.delete"),
      artType: "delete",
      perm: "module_platform:menu:delete",
      run: () => ctx.onDelete(row.id!),
    }
  );
  return actions.filter((a) => a.perm != null && hasAuth(a.perm));
}

/**
 * 菜单表格的列定义与列显示配置
 *
 * @param opCtx 行内操作按钮的回调集合。
 * @returns `columnChecks`（列显隐状态）与 `columns`（列配置）。
 */
export function useMenuColumns(opCtx: MenuRowActionContext) {
  const { hasAuth } = useAuth();

  const formatMenuOperationCell = (row: MenuTable) =>
    renderTableOperationCell(buildMenuRowActions(row, opCtx, hasAuth), {
      wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 menu-table-actions",
    });

  const { columnChecks, columns } = useTableColumns<MenuTable>(
    resolveStatusColumns(() => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "index", label: t("system.crud.index"), width: 60, fixed: "left" },
      { prop: "name", label: t("system.menu.menuName"), minWidth: 200, showOverflowTooltip: true },
      {
        prop: "icon",
        label: t("system.menu.icon"),
        width: 72,
        align: "center",
        formatter: (row: MenuTable) =>
          row.icon
            ? h(FaMenuRouteIcon, { icon: row.icon, style: { verticalAlign: "-0.15em" } })
            : h("span", { class: "text-g-400" }, "—"),
      },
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
        prop: "type",
        label: t("system.menu.menuTypeShort"),
        width: 88,
        align: "center",
        status: {
          1: { type: "warning", text: t("system.menu.typeCatalog") },
          2: { type: "success", text: t("system.menu.typeMenu") },
          3: { type: "danger", text: t("system.menu.typeButton") },
          4: { type: "info", text: t("system.menu.typeExtlink") },
        },
      },
      { prop: "order", label: t("system.crud.order"), width: 80 },
      {
        prop: "route_name",
        label: t("system.menu.routeName"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      {
        prop: "route_path",
        label: t("system.menu.routePath"),
        minWidth: 140,
        showOverflowTooltip: true,
      },
      {
        prop: "permission",
        label: t("system.menu.permission"),
        minWidth: 160,
        showOverflowTooltip: true,
      },
      {
        prop: "component_path",
        label: t("system.menu.componentPath"),
        minWidth: 140,
        showOverflowTooltip: true,
      },
      {
        prop: "active_path",
        label: t("system.menu.activePath"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      {
        prop: "redirect",
        label: t("system.menu.redirect"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      { prop: "link", label: t("system.menu.link"), minWidth: 140, showOverflowTooltip: true },
      {
        prop: "keep_alive",
        label: t("system.menu.keepAlive"),
        width: 96,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "hidden",
        label: t("system.menu.hidden"),
        width: 96,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "affix",
        label: t("system.menu.affixShort"),
        width: 96,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "title",
        label: t("system.menu.menuTitle"),
        minWidth: 100,
        showOverflowTooltip: true,
      },
      {
        prop: "is_iframe",
        label: t("system.menu.isIframe"),
        width: 100,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "is_hide_tab",
        label: t("system.menu.isHideTab"),
        width: 100,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "show_badge",
        label: t("system.menu.showBadgeShort"),
        width: 96,
        status: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
      {
        prop: "show_text_badge",
        label: t("system.menu.showTextBadgeShort"),
        width: 100,
        showOverflowTooltip: true,
      },
      {
        prop: "description",
        label: t("system.crud.description"),
        minWidth: 140,
        showOverflowTooltip: true,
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
        width: 220,
        fixed: "right",
        align: "right",
        formatter: (row: MenuTable) => formatMenuOperationCell(row),
      },
    ])
  );

  return { columnChecks, columns };
}
