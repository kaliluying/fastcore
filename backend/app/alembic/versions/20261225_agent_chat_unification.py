"""为 ai_agent_run 增量添加对话归属、LangSmith 追踪 ID 与运行模式字段。"""

import sqlalchemy as sa
from alembic import op

revision = "20261225_agent_chat_unification"
down_revision = "20261212_hide_system_menu"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_agent_run" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_agent_run")}
    if "chat_session_id" not in columns:
        op.add_column("ai_agent_run", sa.Column("chat_session_id", sa.String(64), nullable=True))
        op.create_index("ix_ai_agent_run_chat_session_id", "ai_agent_run", ["chat_session_id"])
    if "chat_run_id" not in columns:
        op.add_column("ai_agent_run", sa.Column("chat_run_id", sa.String(64), nullable=True))
        op.create_index("ix_ai_agent_run_chat_run_id", "ai_agent_run", ["chat_run_id"])
    if "langsmith_run_id" not in columns:
        op.add_column("ai_agent_run", sa.Column("langsmith_run_id", sa.String(64), nullable=True))
    if "mode" not in columns:
        op.add_column(
            "ai_agent_run",
            sa.Column("mode", sa.String(16), server_default=sa.text("'diagnostic'"), nullable=False),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_agent_run" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_agent_run")}
    if "mode" in columns:
        op.drop_column("ai_agent_run", "mode")
    if "langsmith_run_id" in columns:
        op.drop_column("ai_agent_run", "langsmith_run_id")
    if "chat_run_id" in columns:
        op.drop_index("ix_ai_agent_run_chat_run_id", table_name="ai_agent_run")
        op.drop_column("ai_agent_run", "chat_run_id")
    if "chat_session_id" in columns:
        op.drop_index("ix_ai_agent_run_chat_session_id", table_name="ai_agent_run")
        op.drop_column("ai_agent_run", "chat_session_id")
