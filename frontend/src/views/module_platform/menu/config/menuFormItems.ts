import type { Ref } from "vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type { MenuForm } from "@/api/module_platform/menu";
import { MenuTypeEnum } from "@/enums/system/menu.enum";
import { t } from "@/locales";

/**
 * 新增/编辑抽屉的表单项：条件控制走 hidden，布局走 span 12（半宽）/24（全宽）
 *
 * @param formData 当前表单模型，用于按菜单类型切换字段显隐。
 * @returns Element Plus 表单项配置数组。
 */
export function buildMenuFormItems(formData: Ref<MenuForm>): FormItem[] {
  const menuType = formData.value.type as MenuTypeEnum;
  return [
    { key: "type", label: t("system.menu.menuType"), type: "input" },
    {
      key: "parent_id",
      label: t("system.menu.parentName"),
      type: "input",
      hidden: menuType === MenuTypeEnum.CATALOG,
    },
    {
      key: "name",
      label: t("system.menu.menuName"),
      type: "input",
      props: { placeholder: t("system.menu.menuNamePlaceholder") },
    },
    {
      key: "title",
      label: t("system.menu.menuTitle"),
      type: "input",
      props: { placeholder: t("system.menu.menuTitlePlaceholder") },
    },
    {
      key: "icon",
      label: t("system.menu.icon"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "link",
      label: t("system.menu.link"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.EXTLINK,
    },
    {
      key: "route_name",
      label: t("system.menu.routeName"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "permission",
      label: t("system.menu.permission"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.BUTTON && menuType !== MenuTypeEnum.MENU,
    },
    {
      key: "route_path",
      label: t("system.menu.routePath"),
      type: "input",
      hidden:
        menuType !== MenuTypeEnum.CATALOG &&
        menuType !== MenuTypeEnum.MENU &&
        menuType !== MenuTypeEnum.EXTLINK,
    },
    {
      key: "component_path",
      label: t("system.menu.componentPath"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.MENU,
    },
    {
      key: "active_path",
      label: t("system.menu.activeMenuPath"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.CATALOG && menuType !== MenuTypeEnum.MENU,
    },
    {
      key: "redirect",
      label: t("system.menu.redirect"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.CATALOG && menuType !== MenuTypeEnum.MENU,
    },
    {
      key: "order",
      label: t("system.crud.order"),
      type: "number",
      props: { controlsPosition: "right", min: 1 },
    },
    {
      key: "is_iframe",
      label: t("system.menu.isIframe"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.EXTLINK,
    },
    {
      key: "status",
      label: t("system.crud.status"),
      type: "radiogroup",
      props: {
        options: [
          { label: t("system.crud.enabled"), value: 0 },
          { label: t("system.crud.disabled"), value: 1 },
        ],
      },
    },
    {
      key: "hidden",
      label: t("system.menu.isHidden"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "keep_alive",
      label: t("system.menu.keepAlivePage"),
      type: "input",
      hidden: menuType !== MenuTypeEnum.MENU,
    },
    {
      key: "affix",
      label: t("system.menu.affixTab"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "is_hide_tab",
      label: t("system.menu.isHideTab"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "show_badge",
      label: t("system.menu.showBadge"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON,
    },
    {
      key: "show_text_badge",
      label: t("system.menu.showTextBadge"),
      type: "input",
      hidden: menuType === MenuTypeEnum.BUTTON || !formData.value.show_badge,
    },
    {
      key: "description",
      label: t("system.crud.description"),
      type: "input",
      span: 24,
      props: {
        type: "textarea",
        rows: 4,
        maxlength: 100,
        showWordLimit: true,
        placeholder: t("system.menu.descPlaceholder"),
      },
    },
  ];
}
