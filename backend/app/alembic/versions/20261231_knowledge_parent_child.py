"""新增 ai_knowledge_parent_chunk 表并为 ai_knowledge_chunk 增量添加可空 parent_chunk_id 字段。"""

import sqlalchemy as sa
from alembic import op

revision = "20261231_knowledge_parent_child"
down_revision = "20261231_knowledge_version_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    table_names = set(inspector.get_table_names())

    if not {"sys_user", "ai_knowledge_base", "ai_knowledge_document"}.issubset(table_names):
        return

    if "ai_knowledge_parent_chunk" not in table_names:
        op.create_table(
            "ai_knowledge_parent_chunk",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False, comment="主键ID"),
            sa.Column("uuid", sa.String(64), nullable=False, comment="UUID全局唯一标识"),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, comment="是否已删除(0:未删除 1:已删除)"),
            sa.Column("created_time", sa.DateTime(), nullable=False, comment="创建时间"),
            sa.Column("updated_time", sa.DateTime(), nullable=False, comment="更新时间"),
            sa.Column("deleted_time", sa.DateTime(), nullable=True, comment="删除时间"),
            sa.Column("created_id", sa.Integer(), nullable=True, comment="创建人ID"),
            sa.Column("updated_id", sa.Integer(), nullable=True, comment="更新人ID"),
            sa.Column("deleted_id", sa.Integer(), nullable=True, comment="删除人ID"),
            sa.Column("knowledge_base_id", sa.Integer(), nullable=False),
            sa.Column("document_id", sa.Integer(), nullable=False),
            sa.Column("parent_index", sa.Integer(), nullable=False),
            sa.Column("section_path", sa.String(500), nullable=True),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("token_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
            sa.ForeignKeyConstraint(["created_id"], ["sys_user.id"], onupdate="CASCADE", ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["updated_id"], ["sys_user.id"], onupdate="CASCADE", ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["deleted_id"], ["sys_user.id"], onupdate="CASCADE", ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["knowledge_base_id"], ["ai_knowledge_base.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["document_id"], ["ai_knowledge_document.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            comment="AI knowledge parent chunk",
        )
        op.create_index("ix_ai_knowledge_parent_chunk_id", "ai_knowledge_parent_chunk", ["id"])
        op.create_index("ix_ai_knowledge_parent_chunk_uuid", "ai_knowledge_parent_chunk", ["uuid"], unique=True)
        op.create_index("ix_ai_knowledge_parent_chunk_is_deleted", "ai_knowledge_parent_chunk", ["is_deleted"])
        op.create_index("ix_ai_knowledge_parent_chunk_created_time", "ai_knowledge_parent_chunk", ["created_time"])
        op.create_index("ix_ai_knowledge_parent_chunk_updated_time", "ai_knowledge_parent_chunk", ["updated_time"])
        op.create_index("ix_ai_knowledge_parent_chunk_deleted_time", "ai_knowledge_parent_chunk", ["deleted_time"])
        op.create_index("ix_ai_knowledge_parent_chunk_created_id", "ai_knowledge_parent_chunk", ["created_id"])
        op.create_index("ix_ai_knowledge_parent_chunk_updated_id", "ai_knowledge_parent_chunk", ["updated_id"])
        op.create_index("ix_ai_knowledge_parent_chunk_deleted_id", "ai_knowledge_parent_chunk", ["deleted_id"])
        op.create_index(
            "ix_ai_knowledge_parent_chunk_knowledge_base_id",
            "ai_knowledge_parent_chunk",
            ["knowledge_base_id"],
        )
        op.create_index("ix_ai_knowledge_parent_chunk_document_id", "ai_knowledge_parent_chunk", ["document_id"])

    if "ai_knowledge_chunk" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_knowledge_chunk")}
        indexes = {index["name"] for index in inspector.get_indexes("ai_knowledge_chunk")}
        if "parent_chunk_id" not in columns:
            op.add_column("ai_knowledge_chunk", sa.Column("parent_chunk_id", sa.Integer(), nullable=True))
        if "ix_ai_knowledge_chunk_parent_chunk_id" not in indexes:
            op.create_index("ix_ai_knowledge_chunk_parent_chunk_id", "ai_knowledge_chunk", ["parent_chunk_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    table_names = set(inspector.get_table_names())

    if "ai_knowledge_chunk" in table_names:
        columns = {column["name"] for column in inspector.get_columns("ai_knowledge_chunk")}
        indexes = {index["name"] for index in inspector.get_indexes("ai_knowledge_chunk")}
        if "ix_ai_knowledge_chunk_parent_chunk_id" in indexes:
            op.drop_index("ix_ai_knowledge_chunk_parent_chunk_id", table_name="ai_knowledge_chunk")
        if "parent_chunk_id" in columns:
            op.drop_column("ai_knowledge_chunk", "parent_chunk_id")

    if "ai_knowledge_parent_chunk" in table_names:
        op.drop_table("ai_knowledge_parent_chunk")
