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

## 已确立的规范与对应防回归检查

| 规范 | 单一来源 | 防回归检查 |
| --- | --- | --- |
| 上传/静态/下载目录只有一处定义 | `app/config/setting.py` 的 `UPLOAD_FILE_PATH` / `STATIC_ROOT` | `backend/tests/core/test_config_paths.py` |
| 查询操作符词表只有一份 | `app/core/base_crud.py` 的 `build_conditions` / `SEARCH_OPS` | `backend/tests/core/test_base_crud_filters.py` |
| 状态、账号字段校验只有一份 | `app/core/validator.py` 的 `StatusInt` / `AccountStr` | `backend/tests/core/test_schema_validators.py` |
| 前端依赖方向：`src/api` 不依赖 views/store/router/components/hooks，`src/store` 不依赖 views/components | `frontend/src/api`、`frontend/src/store` 的既有分层 | `frontend/tests/module-boundaries.test.cjs` |
| 知识库文档格式只有一处声明 | `app/plugin/module_ai/knowledge/extractors.py` 的 `SUPPORTED_DOCUMENT_SUFFIXES` / `is_supported_document` | `backend/tests/plugin/module_ai/knowledge/test_document_suffix_support.py` |
| 日期格式只有一处定义 | `frontend/src/utils/common/index.ts` 的 `DATE_FORMAT` / `DATE_TIME_FORMAT` | `frontend/tests/date-format.test.cjs` |
| 目录逃逸判断只有一份实现 | `app/utils/common_util.py` 的 `resolve_within_root` | `backend/tests/core/test_path_containment.py` |
| 浏览器保存文件只有一份实现 | `frontend/src/utils/common/index.ts` 的 `saveBlobDownload` / `saveXlsxDownload` | `frontend/tests/download-helper.test.cjs` |
| AI 模块依赖方向 | `docs/MODULE_DEVELOPMENT.md` | `backend/tests/test_module_boundaries.py`、`frontend/tests/module-boundaries.test.cjs` |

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

## 当前状态

已执行 10 批，全部闭合并通过完整验证：后端 `pytest` 1328 passed（含 7 subtests），前端 `vitest` 333 passed，`node --test` 工具链测试 8 passed，`ruff`、`vue-tsc`、`prettier` 均通过。剩余事项都需要新的判断或更大范围改动，已列入任务池与待确认清单，不再属于「低风险可立即实施」范围。

## 任务池

按价值排序，每项标注可独立实施的前提条件。

- [ ] **文件名清洗去重**：`upload_util.sanitize_filename`、`check_path_traversal`、`_sanitize_target_path` 与 `module_generator` 的文件名校验仍在各自实现，需确认调用差异后再收敛。
- [ ] **前端表格分页状态**：仅 5 处采用 `useTable`，其余视图手写分页状态；迁移需逐个评估，不做批量重写。
- [ ] **前端 utils 层的既存反向依赖**：`utils/navigation`、`utils/ui` 读取 setting/worktab store，`utils/table` 渲染表格组件；暂时无法把「utils 不依赖 store/components」变成硬规则，若要收敛需先把这些能力迁到应用层（router 或 hooks）。
- [ ] **前后端文档格式规则漂移**：前端 `DocumentInspector.vue` 的 `/\\.(txt|md|pdf|docx)$/i` 与后端 `SUPPORTED_DOCUMENT_SUFFIXES` 是两条独立声明，无法共享代码；格式调整时需同步，或改为由接口下发能力描述。
- [ ] **前端分页词汇双轨**：接口契约是 `PageResult`（`items/page_no/page_size/has_next`），`useTable` 内部用 `ApiResponse`（`records/current/size`）并做一次映射；是否统一为一种词汇需要评审，涉及 `useTable` 与 5 个视图。

## 待确认（需要产品/架构决策，暂不实施）

- `ResetPasswordSchema.id` 标注为已弃用，是否可以从 API 契约中移除。
- `build_conditions` 中模板 CRUD 才用到的操作符（`gt`/`ge`/`lt`/`le`/`ne`/`date`/`month` 等）是否随模块模板一起精简。
- `views/module_ai/memory/index.vue` 实为会话记录，与菜单种子数据绑定，重命名需同步数据库与前端测试。
