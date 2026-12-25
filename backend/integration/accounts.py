"""隔离验收用本地账号准备。

种子数据只保留首次登录必须改密的 super 账号，验收脚本统一通过这里创建
可登录的 admin，避免各脚本各自假设账号已存在。
"""

from __future__ import annotations


async def ensure_admin(db, plain_password: str):
    """确保存在可登录的 admin。

    Args:
        db: 异步数据库会话。
        plain_password: 需要写入的明文密码。

    Returns:
        已提交的 admin 用户对象。
    """
    from sqlalchemy import select

    from app.api.v1.module_system.user.model import UserModel
    from app.utils.hash_bcrpy_util import PwdUtil

    admin = (await db.execute(select(UserModel).where(UserModel.username == "admin"))).scalar_one_or_none()
    if admin is None:
        admin = UserModel(username="admin", name="管理员", is_superuser=True, status=0)
        db.add(admin)
    setattr(admin, "password", PwdUtil.hash_password(plain_password))
    setattr(admin, "must_change_password", False)
    admin.is_superuser = True
    admin.status = 0
    admin.avatar = "/api/v1/static/image/avatar.png"
    await db.commit()
    return admin
