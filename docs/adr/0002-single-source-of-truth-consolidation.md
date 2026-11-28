---
status: accepted
---

# 重复实现收敛为单一来源

同一条规则、配置或浏览器/存储操作只保留一处权威实现：路径来自 `settings`，查询操作符词表来自 `build_conditions`，字段校验来自 `app/core/validator.py`，前端保存文件来自 `utils/common`。历史并行实现（`path_conf` 的目录常量、`QueueEnum`、各处复制的校验器与 blob 下载）已删除，真实调用方全部迁移，每类收敛都配有可执行的防回归检查。

选择这样做而不是保留兼容层：这些重复没有真实外部契约，只是内部演化残留，保留会让后续修改需要多点同步并继续分叉。代价是修改变得集中——新增同类能力必须复用既有入口而非另起一份，规范因此需要台账与检查持续维护（见 `docs/ARCHITECTURE_GOVERNANCE.md`）。
