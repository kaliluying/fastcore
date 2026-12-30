# 依赖升级兼容边界

升级记录已归档到 Git 历史（`2026-10-13`）。这里只保留**当前仍然生效**的升级禁令：违反它们会导致运行期故障或工具链断裂。

## 保留的兼容边界

- **FastAPI 0.170.3**：已从 `0.136.3` 升级至 `0.170.3`（暂不安装 `[mcp]` extra，不引入 `fastmcp-slim`；新增核心依赖 `opentelemetry-api`）。[FastAPI 0.137 的发布说明](https://fastapi.tiangolo.com/release-notes/#01370) 将 `router.routes` 改为树状结构，相关路由检查已适配递归遍历；`OPERATION_RECORD_METHOD` 已移除 `"HEAD"` 以避免自动 `HEAD` 路由写入操作日志。`root_path` 已从 `FastAPI(...)` 移除，改为在服务器启动层（`uvicorn.run(..., root_path=settings.ROOT_PATH)`）配置，文档与文件 URL 按 ASGI `scope["root_path"]` 解析。
- **fastapi-limiter 0.2.0**：已从 `0.1.6` 升级到 `0.2.0`，并通过 `pyrate-limiter[redis]` 对接 Redis 限流；`app/core/http_limit.py` 负责生命周期、路由模板/用户维度标识、标准 `Retry-After` 响应头以及 Redis 故障分级降级（读请求 `fail-open`，写请求与登录走进程内有界内存兜底计数）。说明：全局 router 级 `Depends(RateLimiter(...))` 早于 endpoint 级 `get_current_user` 执行，默认情况下 `request.state.ctx` 尚未填充，实际主要按 `ip:{ip}:{route_path}` 维度限流；若未来需按已认证用户精细限流，须在认证依赖之后或前置中间件写入 `ctx` 后挂载。
- **TypeScript 6.0.3**：最新稳定版为 7.0.2，但 [typescript-eslint 8.71.2 的包声明](https://registry.npmjs.org/typescript-eslint/8.71.2) 只支持 `>=4.8.4 <6.1.0`。等待工具链支持后再升级。
