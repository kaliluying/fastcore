# FastCore 代码规则与检查方式

[项目协作规则](../AGENTS.md) · [架构治理台账](ARCHITECTURE_GOVERNANCE.md)

| 规则 | 检查方式与覆盖范围 |
| --- | --- |
| 后端日志调用禁止用 f-string 插值，改用 Loguru 参数化格式（`logger.info("text {}", value)`） | Ruff `G004` + `backend/scripts/check_ruff_baseline.py`，CI 同步运行 |
| 后端布尔列过滤用 `.is_(False)` / `.is_(True)`，禁止 `== False` 比较 | `ruff` 的 `E712`（`backend/pyproject.toml`）检查布尔值相等比较，`.is_()` 写法由评审确认 |
| 未使用的 `noqa` 必须删除，不为已忽略的规则写豁免 | `ruff` 的 `RUF100` |
| 前端禁止 `any`，未知来源用 `unknown` 并收窄 | ESLint `no-restricted-syntax`（`TSAnyKeyword`，error） |
| 前端禁止 `as unknown as` 双重断言 | ESLint `local/no-unknown-assertion`（error） |
| 存储键必须复用键名常量 | ESLint `local/no-literal-storage-key`（error） |
| 类型导入必须写 `import type` | ESLint `@typescript-eslint/consistent-type-imports`（error） |
| `v-html` 只渲染经 DOMPurify 清洗的内容 | ESLint `vue/no-v-html` 默认报错。局部豁免时注明清洗位置，评审核对数据流 |
| barrel 文件不得用同名本地导出遮蔽 `export *` | `frontend/src/utils/ui/index.spec.ts`（vitest） |
| `src/api` 不得依赖 views/store/router/components/hooks。`src/store` 不得依赖 views/components | `frontend/tests/module-boundaries.test.cjs` |
| 上传/静态/下载目录只有 `app/config/setting.py` 一处定义 | `backend/tests/core/test_config_paths.py` |
| 状态/账号校验只有 `app/core/validator.py` 一处实现 | `backend/tests/core/test_schema_validators.py` |
| 日期格式只有 `DATE_FORMAT` / `DATE_TIME_FORMAT` 一处定义 | `frontend/tests/date-format.test.cjs` |
| 浏览器保存文件只有 `saveBlobDownload` / `saveXlsxDownload` 一处实现 | `frontend/tests/download-helper.test.cjs` |
| 业务模块必须显式登记，AI 模块依赖方向固定 | `backend/tests/test_module_boundaries.py` |
| 前端 CI 先构建，再运行 ESLint 和类型检查 | `.github/workflows/architecture.yml` 直接执行 `vite build`。本地 `pnpm build` 先执行 `vue-tsc` |
| 自动导入类型声明由 `postinstall` 生成，不能手工维护 | `frontend/package.json` 的 `postinstall` 触发生成，手工改动由评审核对 |
| 后端不得新增 pyright 基础类型错误 | `backend/scripts/check_types.py` 与 `pyright-baseline.json`（CI） |
| `AuthSchema` 必须带数据库会话（`db` 必填），权限单测传 `AsyncSession()` | pydantic 必填字段 + pyright |
