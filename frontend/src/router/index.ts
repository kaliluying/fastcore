import type { App } from "vue";
import { HOME_ROUTE_NAME, ROOT_LAYOUT_ROUTE_NAME } from "./staticRoutes";
import { router } from "./instance";
import { setupBeforeEachGuard } from "./beforeEach";
import { setupAfterEachGuard } from "./afterEach";
import "@utils/ui";

/**
 * 路由入口：`staticRoutes` 首屏注册；业务路由由 `beforeEach` 内 `RouteRegistry` 动态挂载。
 * `initRouter` 注册前置/后置守卫并 `app.use(router)`。
 *
 * 选择 Hash 模式（createWebHashHistory）而非 History 模式的原因：
 * - 纯静态部署场景下无需服务端 URL 回落配置（NGINX try_files 等）
 * - 兼容 Electron 等非 HTTP 协议环境
 * - 开发环境 HMR 不受影响
 */
export { router };

export async function initRouter(app: App<Element>): Promise<void> {
  setupBeforeEachGuard(router);
  setupAfterEachGuard(router);
  app.use(router);
}

export { HOME_PAGE_PATH } from "./staticRoutes";

export { HOME_ROUTE_NAME, ROOT_LAYOUT_ROUTE_NAME };

/** 动态路由注册与菜单转换（一般从 `@/router` 按需导入） */
export { RouteRegistry, ComponentLoader, RouteTransformer, RouteValidator } from "./core";
export type { ValidationResult } from "./core";
export { IframeRouteManager } from "./staticRoutes";
export { MenuProcessor } from "./MenuProcessor";
