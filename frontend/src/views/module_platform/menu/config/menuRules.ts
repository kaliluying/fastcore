import type { Ref } from "vue";
import type { MenuForm } from "@/api/module_platform/menu";
import { MenuTypeEnum } from "@/enums/system/menu.enum";
import { t } from "@/locales";

/**
 * 新增/编辑抽屉的校验规则
 *
 * @param formData 当前表单模型，重定向校验依赖菜单类型。
 * @returns Element Plus 表单规则对象。
 */
export function buildMenuRules(formData: Ref<MenuForm>) {
  return {
    name: [
      { required: true, message: t("system.menu.menuNamePlaceholder"), trigger: "blur" },
      { min: 2, max: 50, message: t("system.menu.nameLengthRule"), trigger: "blur" },
    ],
    parent_id: [{ required: true, message: t("system.menu.parentRequired"), trigger: "blur" }],
    type: [{ required: true, message: t("system.menu.typeRequired"), trigger: "blur" }],
    order: [{ required: true, message: t("system.menu.orderRequired"), trigger: "blur" }],
    permission: [{ required: true, message: t("system.menu.permissionRequired"), trigger: "blur" }],
    route_name: [{ required: true, message: t("system.menu.routeNameRequired"), trigger: "blur" }],
    route_path: [{ required: true, message: t("system.menu.routePathRequired"), trigger: "blur" }],
    component_path: [
      { required: true, message: t("system.menu.componentPathRequired"), trigger: "blur" },
    ],
    title: [
      { required: true, message: t("system.menu.menuTitlePlaceholder"), trigger: "blur" },
      { min: 2, max: 50, message: t("system.menu.nameLengthRule"), trigger: "blur" },
    ],
    keep_alive: [
      { required: true, message: t("system.menu.keepAliveRequired"), trigger: "change" },
    ],
    hidden: [{ required: true, message: t("system.menu.hiddenRequired"), trigger: "change" }],
    status: [{ required: true, message: t("system.menu.statusRequired"), trigger: "change" }],
    redirect: [
      {
        validator: (_rule: unknown, value: string | undefined, callback: (e?: Error) => void) => {
          if (formData.value.type === MenuTypeEnum.CATALOG) {
            if (value === undefined || value === null || String(value).trim() === "") {
              callback(new Error(t("system.menu.redirectCatalogRequired")));
              return;
            }
          }
          callback();
        },
        trigger: "blur",
      },
    ],
  };
}
