# 架构治理台账

本文件是架构降熵工作的唯一进度来源：已完成批次、已确立的规范、待办任务池和待确认事项都记录在这里。整体架构与开发约定见 `docs/ARCHITECTURE_AND_DEVELOPMENT.md`，模块开发规则见 `docs/MODULE_DEVELOPMENT.md`。

## 治理循环

每批改进都走完整闭环，缺一步就不算完成：

1. 扫描并定位熵（重复实现、平行方案、隐式耦合、失效抽象）。
2. 列出真实调用方，确认哪些契约必须保留。
3. 给出候选方案，选总复杂度最低者（优先删除，其次复用）。
4. 建立行为基线并验证。
5. 一批完整迁移：迁移所有调用方 + 删除被替代实现。
6. 独立复审 diff，运行验证。
7. 把结论固化为可执行的防回归检查。
8. 记录到本文件，一次提交。

约束：不为未来假设增加抽象；不搬目录凑形式；不合并语义不同的概念；不牺牲可读性换行数。删除一层抽象前先做删除测试——复杂性应当收进模块内部，而不是扩散到调用方。

## 从需求定位所有者

依赖方向与跨存储链路见[运行架构图](ARCHITECTURE_AND_DEVELOPMENT.md#系统概览)。下表用于划分并行任务：先认领写入方，消费方只依赖契约，不再保存一份权威状态。路径 `app/` 相对 `backend/`，`src/` 相对 `frontend/`。

| 修改对象 | 权威来源 / 写入方 | 消费方、边界与验证 |
| --- | --- | --- |
| UI 主题、密度、组件行为 | `src/styles/core/_fa-tokens.scss` 是运行时视觉令牌；页面持有临时表单、选择和加载状态 | `src/components` 组合 Element Plus；设计意图见 `design-system/fastcore-quiet-operations/MASTER.md`，根目录预览 HTML 不是应用入口。组件测试 + 浏览器验收 |
| 登录、角色和菜单 | 系统用户/角色、平台菜单持有 SQL 事实；后端权限检查决定能否操作 | `user.store` 持有前端登录信息，授权菜单 → `MenuProcessor` → `RouteRegistry`；隐藏按钮不构成鉴权。见 `docs/SESSION_SECURITY.md` |
| 系统 API / 分页 | 功能 schema 与 `app/common/response.py` 定义线上契约；`app/core/base_crud.py` 实现通用查询 | 前端 `src/api` → HTTP；`PageResult` 是线上数据，页码、筛选和列选择属于视图，不反写接口响应 |
| 模块装配与数据生命周期 | `app/config/modules.py` 显式登记，`app/core/modules.py` 装配；模型约束、Alembic 迁移由后端持有 | 业务组管理自己的路由、权限种子和钩子。分类范例只在开发环境提供，勿据此推导生产路由 |
| 数据访问、缓存、重试 | SQL 保存业务事实；Redis 持有会话相关状态、缓存和锁；知识文档与聊天后台任务分别持有自己的 SQL 租约和提交逻辑 | Chroma / BM25 是检索索引，不是文档授权来源；重试模型请求不等于重试 SQL 事务。见 `docs/AI_BACKGROUND_RELIABILITY.md` |
| 日志、审计、错误 | `app/core/logger.py` 记录运行事件，`module_system/log` 保存用户审计；`app/core/exceptions.py` 负责异常到 HTTP 的转换 | 首页聚合读取审计数据；聊天诊断不拥有审计表。前端传输错误由 `src/utils/http` 解释，页面决定重试交互 |
| 配置、通用工具、构建 | 后端环境值由 `app/config/setting.py` 或模块设置读取；前端 `tsconfig.json` 持有源码路径映射 | Vite、Vitest 和依赖图读取相同的目标目录；`utils` 不等于无依赖的底层，见任务池 |
| 测试与交付 | `backend/pyproject.toml`、`frontend/package.json` 和各自 lockfile | 架构检查、单元测试、临时浏览器链路、正式数据库及外部模型分开验收，见 `docs/TESTING.md`。本地脚本存在不等于远端 CI 已启用 |

静态依赖阅读顺序：`views → hooks / store / api`，`api → HTTP`；后端 `controller → 业务用例 → 数据访问`。AI 跨功能调用白名单以 `backend/tests/test_module_boundaries.py` 为准，不在这里复制。静态图不能证明动态导入、插件声明或生产配置都可运行。

本轮检索过 CodeVault 的 `vertical-feature-module` 样板，其来源就是本项目。本轮没有引入另一套模块注册架构，继续以已有显式注册和分类范例为准。

## 已确立的规范与对应防回归检查

| 规范 | 单一来源 | 防回归检查 |
| --- | --- | --- |
| 上传/静态/下载目录只有一处定义 | `app/config/setting.py` 的 `UPLOAD_FILE_PATH` / `STATIC_ROOT` | `backend/tests/core/test_config_paths.py` |
| 查询操作符词表只有一份 | `app/core/base_crud.py` 的 `build_conditions` / `SEARCH_OPS` | `backend/tests/core/test_base_crud_filters.py` |
| 状态、账号字段校验只有一份 | `app/core/validator.py` 的 `StatusInt` / `AccountStr` | `backend/tests/core/test_schema_validators.py` |
| 前端依赖方向：`src/api` 不依赖 views/store/router/components/hooks，`src/store` 不依赖 views/components | `frontend/src/api`、`frontend/src/store` 的既有分层 | `frontend/tests/module-boundaries.test.cjs` |
| 前端反模式：`any`、`as unknown as`、存储键字面量、未清洗 `v-html`、类型导入写成值导入 | `frontend/eslint.config.mjs` 的选择器与提示文案 | `pnpm lint:eslint:check`（CI `architecture.yml`，现存违规为警告并在 PR 分批清理） |
| 知识库文档格式只有一处声明 | `app/plugin/module_ai/knowledge/extractors.py` 的 `DOCUMENT_SUFFIXES`；查询集合、错误提示和浏览器投影均以它为准 | `backend/tests/plugin/module_ai/knowledge/test_document_suffix_support.py` |
| 日期格式只有一处定义 | `frontend/src/utils/common/index.ts` 的 `DATE_FORMAT` / `DATE_TIME_FORMAT` | `frontend/tests/date-format.test.cjs` |
| 目录逃逸判断只有一份实现 | `app/utils/common_util.py` 的 `resolve_within_root` | `backend/tests/core/test_path_containment.py` |
| 浏览器保存文件只有一份实现 | `frontend/src/utils/common/index.ts` 的 `saveBlobDownload` / `saveXlsxDownload` | `frontend/tests/download-helper.test.cjs` |
| AI 模块依赖方向 | `docs/MODULE_DEVELOPMENT.md` | `backend/tests/test_module_boundaries.py`、`frontend/tests/module-boundaries.test.cjs` |
| 内部显式静态依赖无环 | 后端模块体直接导入；前端可解析的值导入与再导出。具体边界见批次 15 | 两端模块边界测试，由 `.github/workflows/architecture.yml` 在 PR 和主分支推送时执行 |
| 知识库 / 文档列表只有一个索引轮询策略，筛选、初次加载和处理状态判据仍归各页 | `frontend/src/views/module_ai/useIndexingList.ts` | `frontend/src/views/module_ai/indexPolling.spec.ts`、`frontend/tests/index-polling-e2e.cjs` |

补充约定：

- 可配置路径一律进 `settings`；`app/config/path_conf.py` 只保留不可配置的基础设施路径（`BASE_DIR`、`LOG_DIR` 等）。测试与集成 harness 通过 `UPLOAD_FILE_PATH` 环境变量隔离，不要给 `path_conf` 上的常量赋值。
- 字段级校验器抛 `ValueError`（Pydantic 422），业务规则抛 `CustomException`（统一错误响应）。两者不要混用；混用会让字段错误变成 500，`tests/core/test_validation_error_contract.py` 守住这条契约。
- 邮箱格式统一由 `EmailStr` 负责，不要再用正则重复校验；需要中文提示时在 `_VALIDATION_ERROR_MAP` / 前缀归一里处理。
- 查询操作符必须是 `SEARCH_OPS` 中的值，未知操作符直接报错，不再静默降级为无过滤查询。

## 批次记录

| 批次 | 内容 | 提交 |
| --- | --- | --- |
| 1 | 私有存储目录统一由 `settings` 提供，删除 `path_conf` 中三份失效常量，修正 e2e 上传隔离 | `8b1528a1` |
| 2 | 查询操作符词表收敛为唯一的 `build_conditions`，删除 `QueueEnum` | `a2c38f57` |
| 3 | 状态/账号/权限标识校验收敛为 `StatusInt`、`AccountStr` 与 `_permission_value` | `d3314e44` |
| 4 | 浏览器保存文件收敛为 `saveBlobDownload` / `saveXlsxDownload` | `2558e7e9` |
| 5 | 密码长度规则收敛为 `PasswordStr`；字段校验器改抛 `ValueError`，邮箱格式交给 `EmailStr` | `60f4be29` |
| 6 | 上传/知识库/恢复扫描的目录逃逸判断收敛为 `resolve_within_root` | `e9426e01` |
| 7 | 删除前端分页响应的历史形状兼容层（`records/list/rows`、`current/size/limit` 等） | `68a10591` |
| 8 | 日期格式字面量收敛为 `DATE_FORMAT` / `DATE_TIME_FORMAT` | `835c96f1` |
| 9 | 知识库可解析文档格式声明收敛为 `is_supported_document` | `6c168113` |
| 10 | 前端 `api`/`store` 分层方向转为可执行规则 | `aa0c9b11` |
| 11 | Vite、Vitest 和架构测试从 TypeScript 路径派生目录别名，删除三份手写表；保留打包器的目录前缀语义 | `0db89a47` |
| 12 | 创建会话与重命名复用字段类型 `SessionTitle`；保留两个独立 OpenAPI 请求模型，不让更新接口继承创建接口未来可能新增的字段 | `8073d8ae` |
| 13 | 分页响应只沿 `data` 解包一次；分开线上响应、适配器输入和 Hook 返回类型，移除 `useTableImpl` 转发 | `2a5366d7` |
| 14 | 聊天附件、文档上传和替换共用服务端格式的浏览器投影；修复格式扫描根目录指向 `tests/app` 而空跑的问题 | `db6aa8b4` |
| 15 | 将静态环检查扩至两端源码，以同一组边界测试接入本地检查及 CI | `38a28a6d` |
| 16 | 合并知识库与文档页重复的索引轮询、乱序保护与 KeepAlive 停启；两页保留各自的查询、首载顺序和处理中判据 | `refactor(knowledge): 收敛两页索引状态轮询` |

## 当前状态

批次 1–10 的历史记录：后端 `pytest` 1328 passed（含 7 subtests），前端 `vitest` 333 passed，工具链、`ruff`、`vue-tsc`、`prettier` 通过。这不是后来批次或生产环境的验证结果。

2026-11-28 从 `5f4321ae` 在隔离 worktree 继续：基线 902 个受版本控制文件，按源码、模板、迁移、测试、工具链与历史文档分区检查，不等同于逐行审计。批次 11 基线边界检查 4 项，变更后 5 项、全部 333 项 Vitest、`pnpm build`（含类型检查）通过。两个依赖环境均按仓库 lockfile 准备，不加载主工作区私有环境文件。

批次 12：先用 HTTP 契约测试固定修剪空白、原始长度限制和 422，再更换字段实现。`pytest tests/test_api_module_ai.py::TestAiChat tests/test_ai_chat_service.py` 23 项通过；独立复审比较两种请求模型各 14 组输入的值及完整错误，未发现差异。另用 `integration/agent_acceptance.py:provision` 分别启动临时 MySQL 8.4.13、PostgreSQL 18.7 与 Redis 8.12.0：登录 → 创建带空格的标题 → 重命名 → 两个入口各拒绝纯空白、原始超长输入（422）→ 详情读回最后一次成功的标题，两库均通过。未调用外部模型。

批次 13：用户列表的行类型断言在旧实现实际得到 `never`；Axios 外层 `data` 也被读取两次。修复后 `vue-tsc` 与 20 项目标测试通过；独立复审发现自定义适配器接收原始 Axios 响应，已修正声明并加入挂载回归。`node frontend/tests/table-menu-e2e.cjs` 在真实 Chrome 验证两个日志列表独立取数及刷新重放（临时 SQLite、模拟 Redis）。

批次 14：三个入口的选择器、提示和后缀判断已迁移。Chrome 实测无后缀上传被拒、大写 `.MD` 上传到可检索、不支持的替换文件被拒、`.pdf` 隐藏名被拒、大写 `.TXT` 附件解析得到原文。独立复审另跑格式与文档管理 26 项、附件解析与清理 16 项。未把成功上传等同于完整 OCR 验收。

批次 15：扩展已有依赖图而非引入第二套分析服务。按本批实现去重计数，`backend/app` 的 174 个 Python 模块有 529 条内部边；`frontend/src` 的 287 个 TS/TSX/Vue 源文件（含测试，不含 `.d.ts`）有 558 条内部边。两图均未发现环。Python 只计模块体直接写出的无条件目标模块，不推测 `from package import name` 的属性是否为子模块；Vue 按真实脚本块、TS 按源码静态 import/export 建图，不计显式纯类型、动态导入、模板组件自动导入及外部包。它们不证明运行时所有依赖无环。

本地全量结果：后端 1323 项通过（仍有依赖弃用等警告）、Ruff 通过；前端 337 项 Vitest、类型检查、生产构建、18 项工具测试通过（其中 10 项为架构检查，非额外 10 项）。工作流通过 `actionlint` 语法与表达式检查，未在 GitHub 执行。批次 13/14 的本地 Chrome 证据分别为 `.local/acceptance/2026-11-28-ZCHzmV/table-menu-results.json` 和 `.local/acceptance/2026-11-28-9bX5JR/document-format-results.json`，不纳入版本管理。

批次 16：迁移前后分别用两个真实页面组件验证乱序响应、离页/恢复、连续失败、手动重试、后台隐藏及轮询预算。另测深链等待知识库选项时离页，不迟开上传框、不补发首载。最终前端 344 项 Vitest、类型检查、生产构建及架构检查通过。Chrome 实测延迟选项时不提前请求列表；放行后、上传前恰有一次携带正确库 ID 的成功列表响应，随后真实 TXT 上传、两页自动刷新与最终读回成功。为稳定触发轮询，仅在浏览器响应中合成首次“处理中”，后续状态来自真实测试服务；本地证据 `.local/acceptance/2026-11-28-ZKM0A5/index-polling-results.json`。

## 任务池

按价值排序，每项标注可独立实施的前提条件。

- [x] **文件名处理不合并**：`sanitize_filename` 为存储生成清洗后的 basename；`check_path_traversal` 在接收原名时拒绝分隔符；`_sanitize_target_path` 接收允许分隔符的相对目录。模块生成器验证的是生成目标而非用户上传。不以一个宽松的清洗器替代拒绝策略。
- [x] **索引列表的共有状态**：知识库与文档页共用索引轮询，不用普通 `useTable` 替代它。其余分页视图只在查询、刷新和返回契约一致时再迁移；「未使用 `useTable`」本身不是缺陷。
- [ ] **前端 utils 层的既存反向依赖**：`utils/navigation`、`utils/ui` 读取 setting/worktab store，`utils/table` 渲染表格组件；暂时无法把「utils 不依赖 store/components」变成硬规则，若要收敛需先把这些能力迁到应用层（router 或 hooks）。
- [ ] **鉴权与用户模型的运行时依赖**：`app/core/dependencies.py` 在函数内读取系统用户、角色模型，不受模块体无环规则覆盖。先锁定禁用账号、撤销角色、会话刷新和菜单派生的运行时契约，再决定是否改变依赖方向；不为了让图变简单而移动导入。
- [x] **前后端文档格式**：`extractors.DOCUMENT_SUFFIXES` 是有序词表。浏览器保留可独立打包的 JSON 投影，跨端契约测试逐项比对；不因选择文件而请求后端。知识库与聊天仍有不同的大小限制。孤儿文件回收规则是删除许可，而非解析能力，增加可读格式不能自动扩大清理范围。
- [x] **前端分页词汇分界**：`PageResult` 是线上形状；导出的 Hook `fetchData` / `onSuccess` / 自定义适配器使用 `records/current/size`。强制改名会改变源码使用方的契约。保留一次明确映射；不再把表格的本地 `ApiResponse` 类型当成 HTTP 信封推导行类型。

## 待确认（需要产品/架构决策，暂不实施）

- `ResetPasswordSchema.id` 标注为已弃用，是否可以从 API 契约中移除。
- `build_conditions` 中模板 CRUD 才用到的操作符（`gt`/`ge`/`lt`/`le`/`ne`/`date`/`month` 等）是否随模块模板一起精简。
- `views/module_ai/memory/index.vue` 实为会话记录，与菜单种子数据绑定，重命名需同步数据库与前端测试。
