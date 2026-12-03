import { t } from "@/locales";

export type DialogType = "create" | "update" | "detail";

export interface CrudDialogState {
  title: string;
  visible: boolean;
  type: DialogType;
}

/**
 * CRUD 对话框状态管理
 *
 * @example
 * ```ts
 * const { dialogVisible, openDialog, closeDialog } = useCrudDialog();
 * openDialog("create");           // 新增
 * openDialog("update", "修改XX"); // 编辑
 * openDialog("detail", "XX详情"); // 详情
 * closeDialog();                  // 关闭
 * ```
 */
export function useCrudDialog() {
  const dialogVisible = reactive<CrudDialogState>({
    title: "",
    visible: false,
    type: "create",
  });

  function openDialog(type: DialogType, title?: string) {
    dialogVisible.type = type;
    if (type === "create") {
      dialogVisible.title = title ?? t("modal.crudCreate");
    } else if (type === "update") {
      dialogVisible.title = title ?? t("modal.crudUpdate");
    } else {
      dialogVisible.title = title ?? t("modal.crudDetail");
    }
    dialogVisible.visible = true;
  }

  function closeDialog() {
    dialogVisible.visible = false;
  }

  return {
    dialogVisible,
    openDialog,
    closeDialog,
  };
}
