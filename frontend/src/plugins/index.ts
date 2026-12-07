/**
 * Vue 应用插件注册 —— **唯一入口**：`initPlugins`（由 `main.ts` 调用）
 *
 * 约定：
 * - 凡对 `app.use(...)` 的封装，在本目录下独立文件导出 `initXxx(app)`。
 * - `echarts.ts` 为图表按需注册模块，供 `import { echarts } from '@/plugins/echarts'`，不由 `initPlugins` 挂载。
 */

import type { App } from "vue";
import { initGlobDirectives } from "@/directives";
import { initI18n } from "@/locales";
import { initRouter } from "@/router";
import { initStore } from "@stores";
import { initErrorHandle } from "@/utils/sys";
import { initElementPlus } from "./element-plus";
import { initIconify } from "./iconify";

/**
 * 插件注册入口 —— 调用顺序依赖说明：
 *
 * 1. initIconify         离线注册按需裁剪的 Iconify 图标集（异步后台加载）
 * 2. initStore           Pinia 状态管理（路由守卫、指令、组件均依赖 store，须在 router 之前）
 * 3. initRouter          Vue Router（守卫中用到已初始化的 store）
 * 4. initGlobDirectives  全局指令（v-auth、v-ripple 等，依赖 router 的 meta 权限）
 * 5. initErrorHandle     全局错误处理（window.onerror、unhandledrejection）
 * 6. initI18n            国际化（语言包注册）
 * 7. initElementPlus     按需挂载全局指令（v-loading）
 */
export async function initPlugins(app: App<Element>): Promise<void> {
  void initIconify().catch((error) => console.warn("Iconify 图标集加载失败", error));
  initStore(app);
  await initRouter(app);
  initGlobDirectives(app);
  initErrorHandle(app);
  initI18n(app);
  initElementPlus(app);
}
