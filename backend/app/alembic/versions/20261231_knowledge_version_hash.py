"""为 ai_knowledge_document 增量添加 content_hash、embedding 元数据与 chunker_version 字段。"""

import sqlalchemy as sa
from alembic import op

revision = "20261231_knowledge_version_hash"
down_revision = "20261225_agent_chat_unification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_knowledge_document" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_knowledge_document")}
    indexes = {index["name"] for index in inspector.get_indexes("ai_knowledge_document")}
    if "content_hash" not in columns:
        op.add_column("ai_knowledge_document", sa.Column("content_hash", sa.String(64), nullable=True))
    if "ix_ai_knowledge_document_content_hash" not in indexes:
        op.create_index("ix_ai_knowledge_document_content_hash", "ai_knowledge_document", ["content_hash"])
    if "embedding_provider" not in columns:
        op.add_column("ai_knowledge_document", sa.Column("embedding_provider", sa.String(64), nullable=True))
    if "embedding_model" not in columns:
        op.add_column("ai_knowledge_document", sa.Column("embedding_model", sa.String(128), nullable=True))
    if "embedding_dim" not in columns:
        op.add_column("ai_knowledge_document", sa.Column("embedding_dim", sa.Integer(), nullable=True))
    if "chunker_version" not in columns:
        op.add_column("ai_knowledge_document", sa.Column("chunker_version", sa.String(64), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_knowledge_document" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_knowledge_document")}
    indexes = {index["name"] for index in inspector.get_indexes("ai_knowledge_document")}
    if "chunker_version" in columns:
        op.drop_column("ai_knowledge_document", "chunker_version")
    if "embedding_dim" in columns:
        op.drop_column("ai_knowledge_document", "embedding_dim")
    if "embedding_model" in columns:
        op.drop_column("ai_knowledge_document", "embedding_model")
    if "embedding_provider" in columns:
        op.drop_column("ai_knowledge_document", "embedding_provider")
    if "ix_ai_knowledge_document_content_hash" in indexes:
        op.drop_index("ix_ai_knowledge_document_content_hash", table_name="ai_knowledge_document")
    if "content_hash" in columns:
        op.drop_column("ai_knowledge_document", "content_hash")
