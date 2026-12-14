import { ref, watch } from "vue";
import { LOGIN_PANEL_ALIGN_KEY } from "@/constants/storage-keys";

/** 左侧插画背景与右侧登录区的分栏比例 */
export type LoginPanelAlign = "left" | "center" | "right";

function readInitial(): LoginPanelAlign {
  try {
    const v = localStorage.getItem(LOGIN_PANEL_ALIGN_KEY);
    if (v === "left" || v === "center" || v === "right") return v;
  } catch {
    /* 本地存储不可用时沿用默认布局。 */
  }
  /** 默认：插画在左、表单在右 */
  return "right";
}

/**
 * 登录页布局（本地持久化）
 * - left/right：交换品牌与表单列左右位置（列宽约 56%/44%，另留列间距）
 * - center：隐藏插画，全宽背景 + 440px 卡片在顶栏与页脚之间居中悬浮
 */
export function useLoginPanelAlign() {
  const panelAlign = ref<LoginPanelAlign>(readInitial());

  watch(panelAlign, (v) => {
    try {
      localStorage.setItem(LOGIN_PANEL_ALIGN_KEY, v);
    } catch {
      /* 持久化失败时保留本次会话中的布局选择。 */
    }
  });

  return { panelAlign };
}
