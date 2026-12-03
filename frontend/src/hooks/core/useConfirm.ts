/**
 * 确认弹窗 —— 封装 ElMessageBox.confirm 常用配置
 */

import { ElMessageBox } from "element-plus";
import { t } from "@/locales";

/** 删除确认 */
export async function confirmDelete(message = t("confirm.deleteItem")): Promise<void> {
  await ElMessageBox.confirm(message, t("confirm.warningTitle"), {
    confirmButtonText: t("confirm.confirmBtn"),
    cancelButtonText: t("confirm.cancelBtn"),
    type: "warning",
  });
}

/** 批量删除确认 */
export async function confirmBatchDelete(count: number): Promise<void> {
  await ElMessageBox.confirm(
    t("confirm.batchDeleteItems", { count }),
    t("confirm.batchDeleteTitle"),
    {
      confirmButtonText: t("confirm.confirmBtn"),
      cancelButtonText: t("confirm.cancelBtn"),
      type: "warning",
    }
  );
}

/** 状态切换确认 */
export async function confirmToggleStatus(status: number): Promise<void> {
  const action = status === 0 ? t("confirm.enable") : t("confirm.disable");
  await ElMessageBox.confirm(t("confirm.toggleStatus", { action }), t("confirm.warningTitle"), {
    confirmButtonText: t("confirm.confirmBtn"),
    cancelButtonText: t("confirm.cancelBtn"),
    type: "warning",
  });
}

/** 通用确认 */
export async function confirmAction(
  message: string,
  title = t("confirm.warningTitle")
): Promise<void> {
  await ElMessageBox.confirm(message, title, {
    confirmButtonText: t("confirm.confirmBtn"),
    cancelButtonText: t("confirm.cancelBtn"),
    type: "warning",
  });
}
