import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Request
from redis.asyncio.client import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, raiseload, selectinload

from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.permission_cache import get_permission_cache, set_permission_cache
from app.core.redis_crud import RedisCURD
from app.core.request_context import RequestContext
from app.core.security import OAuth2Schema, decode_access_token, verify_session_credentials
from app.core.session_store import delete_session_keys


def _write_request_transaction(method: str) -> bool:
    return method.upper() in {"POST", "PUT", "PATCH", "DELETE"}


async def schedule_after_commit(db: AsyncSession | None, callback: Callable[[], Awaitable[Any]]) -> None:
    """将缓存失效或会话清理绑定到请求事务提交之后；无事务托管时立即执行。"""
    session_info = getattr(db, "info", None)
    if isinstance(session_info, dict) and session_info.get("_managed_by_db_getter"):
        callbacks = session_info.setdefault("_after_commit", [])
        callbacks.append(callback)
        return
    await callback()


async def _run_after_commit_callbacks(callbacks: list[Callable[[], Awaitable[Any]]]) -> None:
    first_error: Exception | None = None
    for callback in callbacks:
        try:
            await callback()
        except Exception as exc:
            if first_error is None:
                first_error = exc
            logger.exception("事务提交后回调执行失败")
    if first_error is not None:
        raise first_error


async def db_getter(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """在依赖退出前提交写请求、回滚读请求或失败请求，并关闭会话。"""
    async with async_db_session() as session:
        session_info = getattr(session, "info", None)
        if isinstance(session_info, dict):
            session_info["_managed_by_db_getter"] = True
        try:
            yield session
            if _write_request_transaction(request.method):
                await session.commit()
                if isinstance(session_info, dict):
                    callbacks = session_info.pop("_after_commit", [])
                    await _run_after_commit_callbacks(callbacks)
            else:
                if isinstance(session_info, dict):
                    session_info.pop("_after_commit", None)
                if session.in_transaction():
                    await session.rollback()
        except BaseException:
            if isinstance(session_info, dict):
                session_info.pop("_after_commit", None)
            await session.rollback()
            raise


async def redis_getter(request: Request) -> Redis:
    """获取Redis连接。

    Args:
        request (Request): 请求对象

    Returns:
        Redis: Redis连接
    """
    return request.app.state.redis


async def _decode_token_info(token: str, redis: Redis) -> tuple[dict, str]:
    """解码 JWT token 返回 (user_info, session_id)。

    JWT sub 现为纯 session_id，完整会话信息从 Redis 读取。

    Args:
        token: JWT token 字符串
        redis: Redis 连接

    Returns:
        (user_info, session_id): 用户信息字典和会话 ID
    """
    payload = decode_access_token(token)
    if not payload or not hasattr(payload, "is_refresh") or payload.is_refresh:
        raise CustomException(msg="非法凭证", code=10401, status_code=401)

    session_id = payload.sub
    raw = await RedisCURD(redis).get(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}")
    if not raw:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)

    user_info = json.loads(raw)

    return user_info, session_id


async def _check_token_online(redis: Redis, session_id: str) -> None:
    """检查 token 是否在线（Redis 中存在对应 session）。

    Args:
        redis: Redis 连接
        session_id: 会话 ID
    """
    online_ok = await RedisCURD(redis).exists(key=f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}")
    if not online_ok:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)


async def _try_sliding_refresh(redis: Redis, session_id: str) -> None:
    """滑动过期续期（仅在 token 剩余不足一半时触发）。

    Args:
        redis: Redis 连接
        session_id: 会话 ID
    """
    if not settings.TOKEN_SLIDING_EXPIRE:
        return

    ttl = await RedisCURD(redis).ttl(key=f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}")
    if ttl > 0 and ttl < settings.ACCESS_TOKEN_EXPIRE_SECONDS // 2:
        await RedisCURD(redis).expire(
            key=f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}",
            expire=settings.ACCESS_TOKEN_EXPIRE_SECONDS,
        )
        await RedisCURD(redis).expire(
            key=f"{RedisInitKeyConfig.REFRESH_TOKEN.key}:{session_id}",
            expire=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        )
        await RedisCURD(redis).expire(
            key=f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}",
            expire=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        )


_ORIG_DECODE_TOKEN_INFO = _decode_token_info
_ORIG_CHECK_TOKEN_ONLINE = _check_token_online
_ORIG_TRY_SLIDING_REFRESH = _try_sliding_refresh


def _build_permission_data(user: Any) -> tuple[dict[str, int], frozenset[int]]:
    permissions: dict[str, int] = {}
    menu_ids: set[int] = set()
    for role in getattr(user, "roles", []) or []:
        if getattr(role, "status", None) != 0 or getattr(role, "is_deleted", False):
            continue
        for menu in getattr(role, "menus", []) or []:
            if getattr(menu, "status", None) != 0 or getattr(menu, "is_deleted", False):
                continue
            menu_id = getattr(menu, "id", None)
            if isinstance(menu_id, int):
                menu_ids.add(menu_id)
            permission = getattr(menu, "permission", None)
            if permission:
                permissions[permission] = menu.id
    return permissions, frozenset(menu_ids)


def _build_permission_map(user: Any) -> dict[str, int]:
    permissions, _ = _build_permission_data(user)
    return permissions


def _session_exceeded_max_lifetime(user_info: dict[str, Any]) -> bool:
    created_at_raw = user_info.get("created_at")
    max_lifetime = settings.SESSION_MAX_LIFETIME_SECONDS
    if not created_at_raw or max_lifetime <= 0:
        return False
    try:
        created_at = datetime.fromisoformat(str(created_at_raw))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        return (datetime.now(UTC) - created_at).total_seconds() > max_lifetime
    except ValueError:
        return False


async def enforce_session_max_lifetime(user_info: dict[str, Any], redis: Redis, session_id: str) -> None:
    """校验会话是否超过绝对最大存活期；超时则清理会话并抛出 401。"""
    if not _session_exceeded_max_lifetime(user_info):
        return
    await delete_session_keys(redis, session_id)
    raise CustomException(msg="登录会话已达到最大有效期，请重新登录", code=10401, status_code=401)


async def _load_user_from_db(
    db: AsyncSession,
    username: str | None = None,
    *,
    user_id: int | None = None,
    populate_existing: bool = False,
    load_menus: bool = True,
):
    """从数据库加载用户（按需预加载角色与菜单关联）。

    使用原始查询以绕过 CRUDBase 的权限过滤，确保用户认证阶段不受数据权限影响。
    角色/菜单链均 eager-loaded，调用方可在会话关闭后安全访问对象属性。

    Args:
        db: 数据库会话
        username: 兼容已有按用户名读取的调用方；会话认证必须传 user_id。
        user_id: 会话绑定的用户主键
        populate_existing: 从当前读快照刷新用户及关联的权限数据
        load_menus: 是否联查角色的菜单列表（命中权限缓存时用 raiseload 跳过）

    Returns:
        UserModel: 已加载认证所需关联的用户 ORM 对象
    """
    from app.api.v1.module_system.role.model import RoleModel
    from app.api.v1.module_system.user.model import UserModel

    role_loader = (
        selectinload(UserModel.roles).options(selectinload(RoleModel.menus), raiseload(RoleModel.users))
        if load_menus
        else joinedload(UserModel.roles).options(raiseload(RoleModel.menus), raiseload(RoleModel.users))
    )
    stmt = (
        select(UserModel)
        .options(role_loader)
        .where(
            UserModel.id == user_id if user_id is not None else UserModel.username == username,
            UserModel.is_deleted.is_(False),
        )
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    result = await db.execute(stmt)
    scalars = result.scalars() if load_menus or not hasattr(result, "unique") else result.unique().scalars()
    user = scalars.first()
    if not user:
        raise CustomException(msg="用户不存在", code=10401, status_code=401)
    if user.status == 1:
        raise CustomException(msg="用户已被停用", code=10401, status_code=401)

    return user


async def _load_authenticated_user(user_id: int, db: AsyncSession | None = None, *, load_menus: bool = True):
    """加载认证用户并脱离会话，避免请求回滚导致认证对象属性过期。"""
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)
    if db is not None:
        user = (
            await _load_user_from_db(db, user_id=user_id)
            if load_menus
            else await _load_user_from_db(db, user_id=user_id, load_menus=False)
        )
        db.expunge_all()
        return user
    async with async_db_session() as auth_db:
        return (
            await _load_user_from_db(auth_db, user_id=user_id)
            if load_menus
            else await _load_user_from_db(auth_db, user_id=user_id, load_menus=False)
        )


async def _load_user_with_cached_permissions(
    user_id: int,
    *,
    db: AsyncSession,
    redis: Redis,
) -> tuple[Any, dict[str, int], frozenset[int]]:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)

    cached = await get_permission_cache(redis, user_id)
    if cached is not None:
        permission_map, menu_ids = cached
        user = await _load_authenticated_user(user_id, db=db, load_menus=False)
        return user, permission_map, menu_ids

    user = await _load_authenticated_user(user_id, db=db, load_menus=True)
    permission_map, menu_ids = _build_permission_data(user)
    if not await set_permission_cache(redis, user.id, permission_map, menu_ids):
        logger.warning("权限缓存写入失败，本次请求改用数据库权限")
    return user, permission_map, menu_ids


_PASSWORD_CHANGE_ALLOW = {
    ("PUT", "/system/user/password/change"),
    ("POST", "/system/auth/logout"),
    ("GET", "/system/user/current/info"),
    # 强制改密后落地的个人中心页要读取自己的在线会话。
    ("GET", "/system/online/current"),
}


def _enforce_password_change(request: Request, user) -> None:
    """首次登录必须改密。只放行改密、退出和查看自己的资料。"""
    if not getattr(user, "must_change_password", False):
        return
    path = request.url.path
    marker = "/system/"
    if marker in path:
        path = path[path.index(marker) :]
    if (request.method.upper(), path) in _PASSWORD_CHANGE_ALLOW:
        return
    raise CustomException(msg="请先修改密码", code=10403, status_code=403)


async def get_current_user(
    request: Request,
    # 在响应和后台审计之前提交或回滚请求事务。
    db: AsyncSession = Depends(db_getter, scope="function"),
    redis: Redis = Depends(redis_getter),
    token: str = Depends(OAuth2Schema),
) -> AuthSchema:
    """获取当前用户。

    用户查询复用请求级数据库会话，并在加载后 `expunge_all()`，
    避免认证对象绑定在随后可能回滚的事务上；`auth.db` 仍指向该请求级会话供写操作使用。

    Args:
        request (Request): 请求对象
        db (AsyncSession): 请求级事务会话
        redis (Redis): Redis连接
        token (str): 访问令牌

    Returns:
        AuthSchema: 认证信息模型
    """
    if not token:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)

    # 处理Bearer token
    if token.startswith("Bearer"):
        token = token.split(" ")[1]

    # 优先使用请求上下文缓存的会话信息（避免重复 Redis 读取与重复 JWT 验签）
    ctx = getattr(request.state, "ctx", None)
    cached_user_info = ctx.jwt_user_info if ctx else None
    can_pipeline = (
        isinstance(redis, Redis)
        and _decode_token_info is _ORIG_DECODE_TOKEN_INFO
        and _check_token_online is _ORIG_CHECK_TOKEN_ONLINE
        and _try_sliding_refresh is _ORIG_TRY_SLIDING_REFRESH
    )

    if can_pipeline:
        if cached_user_info:
            user_info = cached_user_info
            session_id = user_info.get("session_id")
            if not session_id:
                raise CustomException(msg="认证已失效", code=10401, status_code=401)
            access_key = f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}"
            session_key = f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"
            ttl = await redis.ttl(access_key)
            if ttl == -2:
                raise CustomException(msg="认证已失效", code=10401, status_code=401)
        else:
            if (
                ctx
                and ctx.jwt_payload is not None
                and not getattr(ctx.jwt_payload, "is_refresh", True)
                and ctx.jwt_token == token
                and ctx.session_id
            ):
                session_id = ctx.session_id
            else:
                payload = decode_access_token(token)
                if not payload or not hasattr(payload, "is_refresh") or payload.is_refresh:
                    raise CustomException(msg="非法凭证", code=10401, status_code=401)
                session_id = payload.sub
            if not session_id:
                raise CustomException(msg="认证已失效", code=10401, status_code=401)

            session_key = f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"
            access_key = f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}"
            async with redis.pipeline(transaction=False) as pipe:
                pipe.get(session_key)
                pipe.ttl(access_key)
                raw, ttl = await pipe.execute()
            if not raw or ttl == -2:
                raise CustomException(msg="认证已失效", code=10401, status_code=401)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            user_info = json.loads(raw)

        await enforce_session_max_lifetime(user_info, redis, session_id)
        if settings.TOKEN_SLIDING_EXPIRE and 0 < ttl < settings.ACCESS_TOKEN_EXPIRE_SECONDS // 2:
            async with redis.pipeline(transaction=False) as pipe:
                pipe.expire(access_key, settings.ACCESS_TOKEN_EXPIRE_SECONDS)
                pipe.expire(
                    f"{RedisInitKeyConfig.REFRESH_TOKEN.key}:{session_id}",
                    settings.REFRESH_TOKEN_EXPIRE_SECONDS,
                )
                pipe.expire(session_key, settings.REFRESH_TOKEN_EXPIRE_SECONDS)
                await pipe.execute()
    else:
        if cached_user_info:
            user_info = cached_user_info
        else:
            # 降级路径：自行从 Redis 读取会话信息
            user_info, _ = await _decode_token_info(token, redis)

        session_id = user_info.get("session_id")
        if not session_id:
            raise CustomException(msg="认证已失效", code=10401, status_code=401)

        # Redis 在线检查 + 最大存活时长 + 滑动续期
        await _check_token_online(redis, session_id)
        await enforce_session_max_lifetime(user_info, redis, session_id)
        await _try_sliding_refresh(redis, session_id)

    user_id = user_info.get("user_id")
    if not isinstance(user_id, int):
        raise CustomException(msg="认证已失效", code=10401, status_code=401)
    user, permission_map, menu_ids = await _load_user_with_cached_permissions(user_id, db=db, redis=redis)
    verify_session_credentials(user_info, user.id, user.password)

    # 设置请求上下文（仅在当前 request 对象上，业务方通过 request.state.ctx 读取）
    request.state.ctx = replace(
        (getattr(request.state, "ctx", None) or RequestContext()),
        user_id=user.id,
        user_username=user.username,
        session_id=session_id,
        session_info=user_info,
    )

    # 返回的 auth.db 指向请求级事务会话，供后续读写操作使用
    auth = AuthSchema(
        db=db,
        redis=redis,
        permission_map=permission_map,
        menu_ids=menu_ids,
        check_data_scope=False,
        session_id=session_id,
    )
    auth.user = user
    _enforce_password_change(request, user)
    return auth


async def _verify_session(session_id: str, db: AsyncSession, redis: Redis) -> AuthSchema:
    """校验在线会话和当前授权。"""
    await _check_token_online(redis, session_id)
    session_raw = await RedisCURD(redis).get(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}")
    if not session_raw:
        raise CustomException(msg="认证已失效", code=10401, status_code=401)
    if isinstance(session_raw, bytes):
        session_raw = session_raw.decode("utf-8")
    try:
        user_info = json.loads(session_raw)
    except (TypeError, json.JSONDecodeError):
        raise CustomException(msg="认证已失效", code=10401, status_code=401)
    await enforce_session_max_lifetime(user_info, redis, session_id)
    # 会话复核属于实时鉴权路径：不复用权限缓存，避免授权已被撤销时仍在缓存 TTL 内生效。
    user = await _load_authenticated_user(user_info.get("user_id"), db=db, load_menus=True)
    permission_map, menu_ids = _build_permission_data(user)
    verify_session_credentials(user_info, user.id, user.password)
    auth = AuthSchema(
        db=db,
        redis=redis,
        permission_map=permission_map,
        menu_ids=menu_ids,
        check_data_scope=False,
        session_id=session_id,
    )
    auth.user = user
    return auth


class AuthPermission:
    """权限验证类。"""

    def __init__(
        self,
        permissions: list[str] | None = None,
        check_data_scope: bool = True,
    ) -> None:
        """初始化权限验证。

        Args:
            permissions (list[str] | None): 权限标识列表。
            check_data_scope (bool): 是否启用严格模式校验。
        """
        self.permissions = permissions or []
        self.check_data_scope = check_data_scope

    async def __call__(self, auth: AuthSchema = Depends(get_current_user)) -> AuthSchema:
        """调用权限验证。

        Args:
            auth (AuthSchema): 认证信息对象。

        Returns:
            AuthSchema: 认证信息对象。
        """
        # 用 model_copy 派生一份带正确 check_data_scope 的新实例（不修改原实例）
        auth = auth.model_copy(update={"check_data_scope": self.check_data_scope})

        # 超级管理员直接通过
        if auth.user and auth.user.is_superuser:
            return auth

        # 无需验证权限
        if not self.permissions:
            return auth

        # 超级管理员权限标识
        if "*" in self.permissions or "*:*:*" in self.permissions:
            return auth

        # 检查用户是否有角色
        if not auth.user or not auth.user.roles:
            raise CustomException(msg="无权限操作", code=10403, status_code=403)

        # 收集角色菜单权限；若已显式传入 permission_map 或已由认证阶段填充 menu_ids，则不再访问可能未加载的 role.menus。
        role_perms = (
            auth.permission_map
            if (auth.permission_map or auth.menu_ids is not None)
            else _build_permission_map(auth.user)
        )

        if not role_perms:
            raise CustomException(msg="无权限操作", code=10403, status_code=403)

        user_permissions = set(role_perms.keys())

        # 权限验证 - 满足任一权限即可
        if not any(perm in user_permissions for perm in self.permissions):
            logger.error("用户缺少任何所需的权限: {}", self.permissions)
            raise CustomException(msg="无权限操作", code=10403, status_code=403)

        return auth


def require_superadmin(func):
    """装饰器：仅超级管理员可调用 Service 方法。

    自动校验 ``self.auth.user.is_superuser`` 属性，非超管直接抛出 403。
    适用于实例方法（``Service(auth).xxx(...)``），由 ``self.auth`` 取认证上下文。

    用法:
        class XxxService:
            def __init__(self, auth: AuthSchema) -> None:
                self.auth = auth

            @require_superadmin
            async def create(self, data: ...) -> ...:
                ...
    """
    from functools import wraps

    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        if not self.auth.user or not self.auth.user.is_superuser:
            raise CustomException(msg="仅平台管理员可操作", code=10403, status_code=403)
        return await func(self, *args, **kwargs)

    return wrapper
