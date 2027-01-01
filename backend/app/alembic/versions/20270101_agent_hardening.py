"""为 ai_agent_run 增加 allow_write_tools 并为 ai_answer_feedback 增加 contains_runtime_logs。"""

import sqlalchemy as sa
from alembic import op

revision = "20270101_agent_hardening"
down_revision = "20261231_knowledge_parent_child"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    table_names = set(inspector.get_table_names())

    if "ai_agent_run" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_agent_run")}
        if "allow_write_tools" not in columns:
            op.add_column(
                "ai_agent_run",
                sa.Column("allow_write_tools", sa.Boolean(), server_default=sa.true(), nullable=False),
            )

    if "ai_answer_feedback" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_answer_feedback")}
        if "contains_runtime_logs" not in columns:
            op.add_column(
                "ai_answer_feedback",
                sa.Column("contains_runtime_logs", sa.Boolean(), server_default=sa.false(), nullable=False),
            )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    table_names = set(inspector.get_table_names())

    if "ai_answer_feedback" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_answer_feedback")}
        if "contains_runtime_logs" in columns:
            op.drop_column("ai_answer_feedback", "contains_runtime_logs")

    if "ai_agent_run" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_agent_run")}
        if "allow_write_tools" in columns:
            op.drop_column("ai_agent_run", "allow_write_tools")
