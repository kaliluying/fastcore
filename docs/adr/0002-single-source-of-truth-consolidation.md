---
status: accepted
---

# 重复实现收敛为单一来源

同一条规则、配置或浏览器/存储操作只保留一处权威实现：路径来自 `settings`，查询操作符词表来自 `build_conditions`，字段校验来自 `app/core/validator.py`，前端保存文件来自 `utils/common`。历史并行实现（`path_conf` 的目录常量、`QueueEnum`、各处复制的校验器与 blob 下载）已删除，真实调用方全部迁移，每类收敛都配有可执行的防回归检查。

选择这样做而不是保留兼容层：这些重复没有真实外部契约，只是内部演化残留，保留会让后续修改需要多点同步并继续分叉。代价是修改变得集中——新增同类能力必须复用既有入口而非另起一份，规范因此需要台账与检查持续维护（见 `docs/ARCHITECTURE_GOVERNANCE.md`）。

### 源码别名：由类型配置驱动工具链

`frontend/tsconfig.json` 的 `compilerOptions.paths` 是源码别名到目录的权威映射。Vite、Vitest 和静态导入图从这些目录派生前缀映射；TypeScript 自己仍按精确名或通配符匹配。相比维护多份表加快照，派生不需要同步修改消费者；相比更换模块解析方案，不改变现有样式与资源导入。当前协议是一个别名对应一个目录：需要多目标回退或更复杂的通配符时，先修改转换和边界测试，不要另加一张表。

### 可解析文档：跨部署单元保留契约投影

后端解析器决定能读什么。前端打包不要求安装 Python，也不为文件选择器引入配置请求；因此保留一份受契约测试约束的 JSON 产物，而不是第二份手写校验器。格式变动时，从 `backend/` 运行 `uv run --frozen python -c 'import json; from app.plugin.module_ai.knowledge.extractors import DOCUMENT_SUFFIXES; print(json.dumps(DOCUMENT_SUFFIXES))' > ../frontend/src/views/module_ai/documentFormats.json` 刷新投影。文件上传权限、大小限制、历史原件的回收资格都不由此列表决定。

### 索引列表：共享刷新策略，不统一业务状态

知识库和文档页有相同的刷新预算、离页停启、失败后保留列表及乱序保护。删除这层会迫使两个调用方各自处理定时器和响应竞态，因此由 `useIndexingList` 持有；每个页面实例有独立状态，不写全局 store。两页判断“仍在处理”的规则不同：知识库看聚合数量，文档看索引终态。页面传入自己的取数函数与判据，并决定初次查询时机。没有把策略塞进通用 `useTable`，以免普通日志和用户列表也承担索引业务的生命周期。
