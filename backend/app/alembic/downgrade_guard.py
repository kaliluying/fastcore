"""降级目标判定：越过数据保留边界时必须在执行任何迁移前拒绝。

MySQL 的 DDL 不在事务内，逐个迁移执行时边界之上的迁移已经提交；只在边界迁移里拒绝会
留下半降级的库。这里把「目标是否会越过边界」抽成不依赖数据库连接的纯函数，便于测试。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import util
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError

# 降级越过该迁移会删除 Agent 诊断与审批数据，多个迁移在该边界之后也有各自的拒绝逻辑。
AGENT_DATA_REVISION = "20261024_agent_runs"


def crosses_agent_data_boundary(
    script: ScriptDirectory, heads: Sequence[str], target: str | tuple[str, ...] | None
) -> bool:
    """按目标版本判断降级是否会越过 Agent 数据边界；无法解析目标时交给 alembic 自己报错。"""
    if not heads:
        return False
    # 目标不是当前版本的祖先时就是升级，这里不拦截。
    try:
        upper = heads[0] if len(heads) == 1 else tuple(heads)
        steps = script.iterate_revisions(upper, target or "base", select_for_downgrade=True)
        revisions = {step.revision for step in steps}
    except (util.CommandError, RevisionError):
        return False
    return AGENT_DATA_REVISION in revisions
