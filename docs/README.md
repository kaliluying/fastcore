# FastCore 文档目录

FastCore 是单组织企业后端项目骨架，配套管理端并内置 AI 能力。按下面的入口阅读；运行事实以当前源码、依赖声明和有效环境配置为准。

## 开始使用与开发

| 文档                                                            | 内容                                         |
| --------------------------------------------------------------- | -------------------------------------------- |
| [项目介绍与快速开始](../README.md) / [English](../README.en.md) | 项目定位、能力和最短启动步骤                 |
| [后端说明](../backend/README.md)                                | 配置、开发启动、生产初始化和迁移             |
| [管理端说明](../frontend/README.md)                             | 环境配置、路由与构建                         |
| [架构与开发指南](ARCHITECTURE_AND_DEVELOPMENT.md)               | 模块边界、权限链路、数据归属与知识任务恢复   |
| [模块增删改指南](MODULE_DEVELOPMENT.md) | 显式注册、字段修改、功能裁剪与依赖分离 |
| [架构治理台账](ARCHITECTURE_GOVERNANCE.md) | 单一来源规范、已完成批次、优化任务池与待确认事项 |
| [业务模块生成器](MODULE_GENERATOR.md) | CLI 预览、安全写入、前后端 CRUD、迁移和测试 |
| [骨架增删改验收](SKELETON_ACCEPTANCE.md) | 隔离增改、物理裁剪、独立走查与验证边界 |
| [标准模块模板：分类管理](STANDARD_MODULE_TEMPLATE.md)           | 新业务模块从数据库到页面的开发与验收路径     |
| [测试与验收](TESTING.md)                                        | 单测、静态检查、隔离浏览器和真实依赖验收边界 |
| [开发阶段 Loop](DEVELOPMENT_LOOP.md)                            | 新功能、测试修复、独立验证和持续开发的停止条件 |

## AI、安全与运维

| 文档                                                  | 内容                                 |
| ----------------------------------------------------- | ------------------------------------ |
| [知识库文档检查与维护](DOCUMENT_MANAGEMENT.md)        | 文档状态、版本编辑、重建、解析与 OCR |
| [AI 用量与模型能力验证](AI_USAGE_AND_MODEL_CHECKS.md) | 用量账本、调用额度与手动能力检查     |
| [AI 对话流协议](AI_CHAT_STREAMING.md) | SSE 请求、取消、持久化与验收边界 |
| [诊断 Agent 与写操作审批](DIAGNOSTIC_AGENT.md) | 聊天页诊断任务、受限工具、写操作审批与租约恢复 |
| [AI 后台任务与上传恢复](AI_BACKGROUND_RELIABILITY.md) | 记忆提取、知识索引认领与孤儿文件回收 |
| [回答反馈与检索质量评测](AI_QUALITY.md)               | 反馈闭环、数据集、指标与历史比较     |
| [AI 运行日志分析](AI_RUNTIME_LOG_ANALYSIS.md)         | 日志权限、工具调用、追问与证据安全   |
| [OAuth 账号绑定](OAUTH_ACCOUNT_BINDING.md) | GitHub / Gitee / 微信 / QQ 绑定规则 |
| [密码变更与会话失效](SESSION_SECURITY.md) | 会话指纹、改密后强制重登 |
| [数据备份与恢复](BACKUP_AND_RESTORE.md)               | 离线备份、完整性检查和数据库恢复演练 |
| [FastCore 品牌迁移](BRAND_MIGRATION.md)               | 数据库、Redis、日志和本地目录的改名顺序与验收 |

## 视觉与协作

| 文档                                                                         | 内容                               |
| ---------------------------------------------------------------------------- | ---------------------------------- |
| [管理端样式说明](../frontend/src/styles/README.md)                           | 样式入口与页面规范；以 Token 与页面代码为准 |
| [设计系统](../design-system/fastcore-quiet-operations/MASTER.md)         | 颜色、布局、交互和可访问性         |
| [首页设计记录](../design-system/fastcore-quiet-operations/pages/home.md) | 首页信息层级；页面实现以后续代码为准 |
| [项目协作规则](../AGENTS.md)                                                 | 修改范围、数据保护、验证与交付约束 |

根目录 `dashboard-beautify-preview.html` 是早期 Quiet Operations 静态预览，仅作历史色板参考，不代表当前登录页、首页与 AI 对话的落地视觉。

## 历史与本地材料

历史验收记录（功能补齐、UX 任务、骨架设计讨论、知识库生命周期验收、后端架构修复、深度测试审计、后端组装研究）已删除，需要时从 Git 历史取回；其中的测试数量与提交状态不代表当前工作区。

| 文档 | 性质 |
| --- | --- |
| [依赖升级兼容边界](DEPENDENCY_UPGRADE_2026-10-13.md) | 当前不能升级的三个依赖与原因 |

本地工作区可能还有 `backend/integration/README.md`（真实依赖验收）；未提交材料不保证出现在新克隆中，使用前核对文件与依赖是否存在。

## 维护约定

根 README 保留定位与快速开始；子项目 README 维护各自命令；架构指南维护跨端调用链；专题文档维护用例、限制与验收方式。历史记录不改写成当前事实。名称与内部标识统一为 FastCore；数据库、Redis 前缀、日志和目录变更需在现有实例中完成迁移后再启用。
