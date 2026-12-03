"""导入用户下次登录必须修改密码。"""

import sqlalchemy as sa
from alembic import op

revision = "20261203_must_change_password"
down_revision = "20261117_agent_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "sys_user" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("sys_user")}
    if "must_change_password" in columns:
        return
    op.add_column(
        "sys_user",
        sa.Column("must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "sys_user" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("sys_user")}
    if "must_change_password" in columns:
        op.drop_column("sys_user", "must_change_password")
