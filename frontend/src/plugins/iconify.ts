/**
 * 本地注册按需裁剪后的 Iconify 图标集，实现离线显示（不再从 CDN 或全量包加载）
 */
import { addCollection } from "@iconify/vue";

export async function initIconify(): Promise<void> {
  const { iconifyCollections } = await import("virtual:iconify-subset");
  for (const collection of iconifyCollections) {
    addCollection(collection);
  }
}
