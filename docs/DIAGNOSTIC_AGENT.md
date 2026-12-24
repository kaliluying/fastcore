# 统一对话 Agent 与写操作审批

AI 对话页将普通问答、知识库检索、运行日志排查与受限业务写操作统一收敛到主对话 Agent（`chat_agent` 模式）。用户直接在主对话提问，模型按当前账号权限与上下文按需调用受限工具，并在消息流内联展示工具卡片、分析摘要、引用依据与写操作审批卡片；写操作必须先生成变更预览，由用户在消息内逐项批准后才会执行。

旧独立诊断抽屉（`FaDiagnosticAgent.vue`）与 `/ai/agent/*` 接口已移除，所有能力均通过 `/ai/chat/*` 统一提供。

## 边界

- 沿用 `module_ai:chat:ws` 权限；任务、进度、结果、审批与取消操作只允许任务本人访问，超级管理员也不能读取或操作他人的任务。
- 运行日志仍仅供超级管理员查询（非超管绝不暴露 `query_runtime_logs` 工具定义）；知识库限定为当前提问显式选择且当前仍可访问的库，模型不能自行指定其他库。
- 含运行日志的对话轮次在 `ai_chat_session.runs` 中只保存 `agent_run_id` 指针，不持久化日志正文或日志 citations；读取会话详情（`GET /ai/chat/detail/{session_id}`）时实时复核超管与知识库权限，撤权后自动剥离敏感正文、引用、事件与审批记录。
- 后台任务绑定发起时的登录会话。退出登录、会话过期、密码变化、用户停用或权限撤销后，不再放行不符合授权的新操作。恢复、执行派生工具、向模型发送上下文及发布新结果时，复核所用只读证据的权限。
- 绑定写工具或运行日志工具的轮次不注入长期记忆，也不入队记忆提取任务；普通只读/闲聊轮次保持单次模型调用与相关性记忆注入。
- 日志、知识内容和模型输出均属于不可信数据。内置只读工具只有运行日志查询与知识库检索，不提供 SQL、Shell、文件路径或任意 HTTP。
- 写工具只来自业务模块显式注册的工具清单，权限按注册时声明的权限码逐次校验；模型只能调用当前账号已获授权且模块已启用的工具，不能指定表名、SQL 或任意对象 ID 之外的操作。

## 执行与恢复

`ai_agent_run` 保存任务、计数、租约、会话关联（`chat_session_id` / `chat_run_id` / `langsmith_run_id`）和模型消息检查点；`ai_agent_event` 保存单调递增的进度事件；`ai_agent_approval` 保存写操作审批记录。三张表由 AI 清单显式注册，并由 Alembic 增量迁移创建。

主对话请求通过 `POST /ai/chat/stream` 创建并直连流式执行当前任务（无轮询延迟），同时后台 worker 由生产生命周期启动，负责断线恢复、异常退出后的租约接管与审批后的任务唤醒。用户点击取消（`POST /ai/chat/agent-runs/{run_id}/cancel`）会更新任务终态并同步关闭待审批记录。取消会在工具/模型调用前做最后一次持久状态检查，已准入的外部调用可能继续至返回或超时，晚到结果不能覆盖取消状态。

任务领取使用 SQL 锁、条件更新和所有者 token。每个检查点检查当前 token、运行状态和租约；新 worker 接管后，旧 worker 的结果无法写回。正常关闭释放租约，异常退出后租约到期可以恢复。

检查点保存模型提出的工具批次，以及每个已完成工具的返回消息。恢复时只重新执行未保存结果的只读调用。写调用不参与自动重放：没有审批记录时先暂停任务生成预览，有审批记录但没有执行结果消息时任务直接失败并提示重新发起，避免重复修改。

检查点保留 Responses 推理项及工具调用项标识、Anthropic thinking 签名等后续请求所需的协议字段；这些字段仅在服务端保存与回传，不作为公开进度或回答展示。工具参数仍按白名单校验、规范化并脱敏，结构化工具块由校验后的参数重建。

## 交互与内联卡片

- 工具调用在主对话消息中按调用编号和执行尝试归并为可折叠内联卡片（`FaAgentToolCard`），展示运行、完成或中断状态、耗时及证据数量；展开后可查看校验及脱敏后的查询参数、结果概要和引用。
- 写操作在主对话消息中以内联审批卡片（`FaAgentApprovalCard`）呈现，展示人类可读的工具标题（不暴露内部工具名）、变更摘要、字段变更明细、影响对象 ID 与副作用说明。
- 同一个对话会话存在待处理的写操作审批（`awaiting_approval`）时，主对话输入区会提示锁定，后端也会以 409（`pending_approval_required`）拦截同会话的新提问，其他会话不受影响。
- 用户在卡片中点击批准或拒绝后，前端通过 `GET /ai/chat/agent-runs/{run_id}/stream?after_seq=...` 自动续接 SSE 事件流直至本轮完成；切换会话或刷新页面时，通过 `GET /ai/chat/detail/{session_id}` 自动水合并恢复工具卡片与待审批状态。
- 模型通过适配器的流式接口返回真实文本及工具分片，运行器只将普通文本作为公开分析与最终回答输出，不展示 reasoning、thinking、签名或加密推理。

默认每个任务最多 6 次模型调用、10 次工具调用，每次执行最长 180 秒，租约 210 秒，最多领取 3 次。调用计数在发起调用之前提交，恢复不重置预算。上下文序列化后最多 80,000 字符，最终报告最多 12,000 字符。每人最多 3 个进行中（`pending`/`running`/`awaiting_approval`）的任务。用户每日模型调用额度仍由原用量模块核算。

提交编号（`request_id`）在用户范围内唯一：相同编号和相同输入返回原任务，相同编号但输入变化返回 409 冲突。

## 写工具与审批

业务模块用 `app/core/ai_tools.py` 的 `@ai_tool` 装饰器声明工具，并在自己的 `ModuleSpec.ai_tools` 中以 `"模块路径:TOOLS"` 显式引用；加载时校验工具名全局唯一、权限属于该模块，写工具必须提供预览函数和面向用户的 `title`（审批卡片显示该名称，不暴露内部工具名）。Agent 不会扫描目录，也不会调用未注册的工具。

一次写调用的流程：

1. 模型给出工具名与参数，运行器按工具的参数模型严格校验，并把任务置为 `awaiting_approval`；此时不执行任何写操作。
2. 预览函数返回 `summary`、`changes`、`affected_ids`、`side_effects` 和 `revision`（运行器补充 `title`）；`revision` 由当前数据状态推导，用于检测审批期间的数据变化。审批记录是唯一审计凭据，因此预览不截断：变更超过 20 项、影响对象超过 50 个或 `revision` 超过 255 字符时直接返回 422，任务失败并提示缩小目标后重新发起，而不是少报被改动的数据。
3. 用户在主对话消息的审批卡片中批准或拒绝。批准时在 MySQL/PostgreSQL 切换至 `READ COMMITTED`，校验登录会话、工具权限、证据权限和参数，再以 `for_update=True` 调用预览（锁定并重读 `revision` 依赖的业务行，不修改数据）。版本匹配后、执行前再次验权；写入和审批记录在同一事务中提交。首次预览使用 `for_update=False`。拒绝时任务恢复运行且不修改数据。
4. 执行结果作为工具消息写回检查点。已准入的写操作成功返回后，若执行回执因证据权限撤回不能公开，仍提交写入和审批审计，事件和检查点只保存中性执行回执。恢复任务仍需通过证据权限检查。重复批准返回同一结果，不会重复执行。同一任务中被拒绝过的相同写操作（工具名与规范化参数一致）不会因为模型换了调用编号而再次生成审批卡片，拒绝结果直接作为该次调用的工具消息返回。

`ai_agent_approval` 保存工具名、参数、预览、`revision`、审批人、审批时间和状态，用于审计与幂等；取消任务会把该任务待审批的记录一并置为 `cancelled` 并记录决定人与时间；写工具的返回值同样按不可信数据处理。审批卡片只显示预览内容，批准前不显示“已修改”。

## 模块关系与接口

AI 内部依赖保持严格单向：`chat → agent.public → shared / knowledge.public / memory.public`，`quality → shared / chat.public / knowledge.*`；应用由 `module.py` 和 `plugin.toml` 装配。实际部署路径包含统一 API 前缀 `/api/v1`。

| 接口                                                        | 用途                                        |
| ----------------------------------------------------------- | ------------------------------------------- |
| `POST /ai/chat/stream`                                      | 主对话统一 Agent SSE 入口（创建并实时推流） |
| `GET /ai/chat/agent-runs`                                   | 读取本人最近 Agent 任务摘要                 |
| `GET /ai/chat/agent-runs/{run_id}?after_seq=0`              | 读取快照及指定序号后的增量事件              |
| `GET /ai/chat/agent-runs/{run_id}/stream?after_seq=0`       | 审批后恢复续流与断线重连 SSE                |
| `POST /ai/chat/agent-runs/{run_id}/approvals/{approval_id}` | 批准或拒绝一次写操作                        |
| `POST /ai/chat/agent-runs/{run_id}/cancel`                  | 幂等取消本人任务并关闭待审批记录            |

任务摘要不返回内部检查点、登录会话、租约 token 或模型认证信息。列表不返回报告正文与引用；详情和会话水合重新检查所选资料的可见性。

迁移 `20261024_agent_runs`、`20261117_agent_approvals` 与 `20261224_unify_chat_agent` 增量演进表结构，不删除历史证据。为避免删除历史证据或 bootstrap 创建的表，存在 Agent 表时拒绝自动降级；回退代码和删除历史记录是不同操作。

## 设计参考与验证

本地样板库 `durable-agent-run-projection` 的稳定任务标识、事件序号和持久进度采用关系库实现；不引入文件投影。`scheduler-reconciliation` 仅参考数据库事实和租约恢复，不引入全局调度 Leader。`contextual-command-surface` 的写入审批按本版实现：预览阶段不产生副作用，批准时重验权限与数据版本，审批记录包含审批人、时间、参数和影响对象。

自动回归位于 `backend/tests/test_ai_agent_runtime.py`（含暂停、拒绝、重复批准、`revision` 变化与权限撤销）、`backend/tests/test_ai_agent_api.py`（统一 `/ai/chat/agent-runs/*` 接口边界与旧 `/ai/agent/*` 404 验证）、`backend/tests/test_ai_agent_chat_unification.py`、`backend/tests/test_ai_chat_agent_phase2.py`、工具测试与 `backend/tests/test_feature_migrations.py`；`backend/tests/test_ai_tool_stream.py` 使用实际 OpenAI Chat、Responses、Anthropic SDK 解析确定性 HTTP SSE，验证公开文本与工具分片合并。SQLite/mock 结果不能代替真实 MySQL、PostgreSQL、Redis 与浏览器证据；确定性本地模型只能验证执行链路，不能证明外部供应商兼容性或真实诊断质量。

从 `backend/` 运行：

```sh
uv run --no-sync pytest -q tests/test_ai_agent_runtime.py tests/test_ai_agent_api.py tests/test_ai_agent_tools.py tests/test_ai_agent_chat_unification.py tests/test_ai_chat_agent_phase2.py
uv run --no-sync python -m unittest discover -s integration -p test_agent_acceptance.py
uv run --no-sync python integration/agent_acceptance.py --database-type both
uv run --no-sync python integration/approval_acceptance.py both
```

真实验收脚本使用本机已安装的 MySQL、PostgreSQL、Redis 和 Chrome，在系统临时目录创建独立数据库、Redis、配置和前端副本，使用随机本机端口，不加载仓库环境文件，也不连接已有业务数据库；结束后停止子进程，保留 JSON 报告、日志和浏览器截图。`approval_acceptance.py` 以 `ENVIRONMENT=dev` 启动，验证新建分类预览与批准、删除分类拒绝与批准，以及真实 Chrome 在主对话消息内点击审批卡片完成软删除的全链路。
