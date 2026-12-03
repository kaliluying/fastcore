import { computed } from "vue";
import type { DescriptionsItem } from "@/components/others/fa-descriptions/index.vue";
import { t } from "@/locales";

/** 菜单详情抽屉的字段列表（顺序即展示顺序） */
export const menuDetailItems = computed<DescriptionsItem[]>(() => {
  const items: DescriptionsItem[] = [
    { label: t("system.menu.idCol"), prop: "id" },
    { label: t("system.menu.menuName"), prop: "name" },
    { label: t("system.menu.menuType"), prop: "type", slot: "type" },
    { label: t("system.menu.icon"), prop: "icon", slot: "icon" },
    { label: t("system.menu.permission"), prop: "permission" },
    { label: t("system.menu.routeName"), prop: "route_name" },
    { label: t("system.menu.routePath"), prop: "route_path" },
    { label: t("system.menu.componentPath"), prop: "component_path" },
    { label: t("system.menu.activeMenuPath"), prop: "active_path" },
    { label: t("system.menu.redirect"), prop: "redirect" },
    { label: t("system.menu.link"), prop: "link" },
    { label: t("system.menu.parentId"), prop: "parent_id" },
    { label: t("system.menu.parentName"), prop: "parent_name" },
    {
      label: t("system.menu.keepAlive"),
      prop: "keep_alive",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    {
      label: t("system.menu.hidden"),
      prop: "hidden",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    { label: t("system.menu.menuTitle"), prop: "title" },
    {
      label: t("system.menu.affix"),
      prop: "affix",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    {
      label: t("system.menu.isIframe"),
      prop: "is_iframe",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    {
      label: t("system.menu.isHideTab"),
      prop: "is_hide_tab",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    {
      label: t("system.menu.showBadge"),
      prop: "show_badge",
      tag: {
        map: {
          true: { type: "success", text: t("system.crud.yes") },
          false: { type: "danger", text: t("system.crud.no") },
        },
      },
    },
    { label: t("system.menu.showTextBadge"), prop: "show_text_badge" },
    {
      label: t("system.crud.status"),
      prop: "status",
      tag: {
        map: {
          0: { type: "success", text: t("system.crud.enabled") },
          1: { type: "danger", text: t("system.crud.disabled") },
        },
      },
    },
    { label: t("system.crud.order"), prop: "order" },
    { label: t("system.crud.createdTime"), prop: "created_time" },
    { label: t("system.crud.updatedTime"), prop: "updated_time" },
    { label: t("system.crud.description"), prop: "description", span: 4 },
  ];
  return items;
});
