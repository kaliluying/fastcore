"""AI 模型配置增加向量模型配置字段。"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_embedding_model_config"
down_revision = "20261203_must_change_password"
branch_labels = None
depends_on = None

_EMBEDDING_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("embedding_provider", sa.String(32)),
    ("embedding_base_url", sa.String(500)),
    ("embedding_model", sa.String(200)),
    ("local_embedding_model", sa.String(200)),
    ("encrypted_embedding_api_key", sa.Text()),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_model_config" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_model_config")}
    for name, column_type in _EMBEDDING_COLUMNS:
        if name not in columns:
            op.add_column("ai_model_config", sa.Column(name, column_type, nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ai_model_config" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("ai_model_config")}
    for name, _column_type in reversed(_EMBEDDING_COLUMNS):
        if name in columns:
            op.drop_column("ai_model_config", name)
