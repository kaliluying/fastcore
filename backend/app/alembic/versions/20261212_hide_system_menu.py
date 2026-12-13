"""隐藏系统「菜单管理」导航入口，仅对已有部署生效。

新库由种子数据直接写入 hidden=true；种子不会更新已有菜单，因此旧部署需通过本迁移收敛。
管理员之后在界面上的显隐设置不会再被启动流程覆盖。
"""

from alembic import op
from sqlalchemy import inspect

revision = "20261212_hide_system_menu"
down_revision = "20261207_embedding_model_config"
branch_labels = None
depends_on = None


def _menu_table_ready() -> bool:
    inspector = inspect(op.get_bind())
    if "platform_menu" not in inspector.get_table_names():
        return False
    columns = {column["name"] for column in inspector.get_columns("platform_menu")}
    return {"hidden", "route_name"} <= columns


def upgrade() -> None:
    if _menu_table_ready():
        op.execute("UPDATE platform_menu SET hidden = TRUE WHERE route_name = 'Menu'")


def downgrade() -> None:
    if _menu_table_ready():
        op.execute("UPDATE platform_menu SET hidden = FALSE WHERE route_name = 'Menu'")
