# 依赖升级兼容边界

升级记录已归档到 Git 历史（`2026-10-13`）。这里只保留**当前仍然生效**的升级禁令：违反它们会导致运行期故障或工具链断裂。

## 保留的兼容边界

- **FastAPI 0.136.3**：最新稳定版为 0.143.0，但 [FastAPI 0.137 的发布说明](https://fastapi.tiangolo.com/release-notes/#01370) 明确将 `router.routes` 改为树状结构。现有 fastapi-limiter HTTP 实现直接遍历扁平路由，在新结构下报 `_IncludedRouter` 没有 `path`。保留最后一个采用原结构的补丁版本。
- **fastapi-limiter 0.1.6**：[0.2.0](https://pypi.org/project/fastapi-limiter/0.2.0/) 移除了 FastAPILimiter 的 Redis 初始化/关闭接口，改用 pyrate-limiter，构造和回调接口也变化。本轮保留已有 Redis 固定窗口和生命周期语义；迁移该限流实现后才能继续升级 FastAPI。
- **TypeScript 6.0.3**：最新稳定版为 7.0.2，但 [typescript-eslint 8.71.2 的包声明](https://registry.npmjs.org/typescript-eslint/8.71.2) 只支持 `>=4.8.4 <6.1.0`。等待工具链支持后再升级。
