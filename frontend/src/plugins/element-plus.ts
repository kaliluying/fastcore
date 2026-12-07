import type { App } from "vue";
import { ElLoading } from "element-plus";

/**
 * 按需注册 Element Plus 全局能力（`v-loading` 指令与 `$loading` 服务）。
 *
 * 其余组件与方法（`ElButton`、`ElMessage` 等）由 `unplugin-vue-components` 与
 * `unplugin-element-plus` 按需自动导入，不再整包全量挂载。
 */
export function initElementPlus(app: App<Element>): void {
  app.use(ElLoading);
}
