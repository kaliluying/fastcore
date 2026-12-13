"""Add human approval for AI write tools; retain history on downgrade."""

import sqlalchemy as sa
from alembic import op

revision = "20261117_agent_approvals"
down_revision = "20261114_last_login_naive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "ai_agent_run" not in existing:
        return
    # SQLite 不限制 VARCHAR 长度且不支持 ALTER COLUMN；其它数据库需要容纳 awaiting_approval。
    if bind.dialect.name != "sqlite":
        op.alter_column(
            "ai_agent_run",
            "status",
            existing_type=sa.String(16),
            type_=sa.String(32),
            existing_nullable=False,
        )
    if "ai_agent_approval" not in existing:
        op.create_table(
            "ai_agent_approval",
            sa.Column("approval_id", sa.String(32), primary_key=True),
            sa.Column(
                "run_id", sa.String(32), sa.ForeignKey("ai_agent_run.run_id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("call_id", sa.String(128), nullable=False),
            sa.Column("tool_name", sa.String(64), nullable=False),
            sa.Column("arguments", sa.JSON(), nullable=False),
            sa.Column("preview", sa.JSON(), nullable=False),
            sa.Column("revision", sa.String(255), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decided_id", sa.Integer(), nullable=True),
            sa.UniqueConstraint("run_id", "call_id", name="uq_ai_agent_approval_call"),
        )


def downgrade() -> None:
    raise RuntimeError("写操作审批记录与诊断证据需要保留；请先备份并显式处理 Agent 数据表后再降级")
