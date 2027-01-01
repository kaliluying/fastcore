"""将 ai_agent_run.allow_write_tools 默认值改为 false，并为 ai_memory_extraction_job 增加 created_at。"""

import sqlalchemy as sa
from alembic import op

revision = "20270102_memory_ctx_hardening"
down_revision = "20270101_agent_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_names = set(inspector.get_table_names())

    if "ai_agent_run" in table_names:
        columns = {column["name"]: column for column in inspector.get_columns("ai_agent_run")}
        allow_col = columns.get("allow_write_tools")
        if allow_col is not None:
            current_default = str(allow_col.get("default") or "").strip().strip("'\"()").lower()
            if current_default not in {"0", "false"}:
                with op.batch_alter_table("ai_agent_run") as batch_op:
                    batch_op.alter_column(
                        "allow_write_tools",
                        existing_type=sa.Boolean(),
                        existing_nullable=False,
                        server_default=sa.false(),
                    )

    if "ai_memory_extraction_job" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_memory_extraction_job")}
        if "created_at" not in columns:
            with op.batch_alter_table("ai_memory_extraction_job") as batch_op:
                batch_op.add_column(
                    sa.Column(
                        "created_at",
                        sa.DateTime(),
                        server_default=sa.text("CURRENT_TIMESTAMP"),
                        nullable=False,
                    )
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_names = set(inspector.get_table_names())

    if "ai_memory_extraction_job" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_memory_extraction_job")}
        if "created_at" in columns:
            with op.batch_alter_table("ai_memory_extraction_job") as batch_op:
                batch_op.drop_column("created_at")

    if "ai_agent_run" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_agent_run")}
        if "allow_write_tools" in columns:
            with op.batch_alter_table("ai_agent_run") as batch_op:
                batch_op.alter_column(
                    "allow_write_tools",
                    existing_type=sa.Boolean(),
                    existing_nullable=False,
                    server_default=sa.true(),
                )
