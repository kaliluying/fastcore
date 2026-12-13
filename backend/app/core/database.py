from typing import Any, cast

from fastapi import FastAPI
from redis import exceptions
from redis.asyncio import Redis
from sqlalchemy import Executable, Index, inspect
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config.setting import settings
from app.core.base_model import MappedBase
from app.core.exceptions import CustomException
from app.core.logger import logger


def create_async_engine_and_session(
    db_url: str = settings.ASYNC_DB_URI,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """获取异步数据库会话连接。

    Args:
        db_url (str): 异步数据库 URL，默认取配置项 ASYNC_DB_URI。

    Returns:
        tuple[AsyncEngine, async_sessionmaker[AsyncSession]]: 异步数据库引擎和会话工厂。
    """
    try:
        if not settings.SQL_DB_ENABLE:
            raise CustomException(
                msg="请先开启数据库连接",
                data="请启用 app/config/setting.py: SQL_DB_ENABLE",
            )
        # 异步数据库引擎
        if settings.DATABASE_TYPE == "sqlite":
            async_engine = create_async_engine(
                url=db_url,
                echo=settings.DATABASE_ECHO,
                echo_pool=settings.ECHO_POOL,
                pool_pre_ping=settings.POOL_PRE_PING,
                future=settings.FUTURE,
                pool_recycle=settings.POOL_RECYCLE,
            )
        else:
            async_engine = create_async_engine(
                url=db_url,
                echo=settings.DATABASE_ECHO,
                echo_pool=settings.ECHO_POOL,
                pool_pre_ping=settings.POOL_PRE_PING,
                future=settings.FUTURE,
                pool_recycle=settings.POOL_RECYCLE,
                pool_size=settings.POOL_SIZE,
                max_overflow=settings.MAX_OVERFLOW,
                pool_timeout=settings.POOL_TIMEOUT,
                pool_use_lifo=settings.POOL_USE_LIFO,
            )
    except Exception as e:
        logger.error(f"❌ 数据库连接失败 {e}")
        raise
    else:
        # 异步数据库会话工厂
        AsyncSessionLocal = async_sessionmaker[AsyncSession](
            bind=async_engine,
            autocommit=settings.AUTOCOMMIT,
            autoflush=settings.AUTOFLUSH,
            expire_on_commit=settings.EXPIRE_ON_COMMIT,
            class_=AsyncSession,
        )
        return async_engine, AsyncSessionLocal


async_engine, async_db_session = create_async_engine_and_session(settings.ASYNC_DB_URI)


async def create_tables() -> None:
    """创建数据库表（根据 ORM metadata）。"""
    async with async_engine.begin() as coon:
        await coon.run_sync(MappedBase.metadata.create_all)


_CORE_SCHEMA_INDEXES: list[Index] | None = None


def _get_schema_indexes() -> list[Index]:
    """返回固定的核心复合索引定义。"""
    global _CORE_SCHEMA_INDEXES
    if _CORE_SCHEMA_INDEXES is None:
        from app.api.v1.module_system.role.model import RoleMenusModel
        from app.api.v1.module_system.user.model import UserRolesModel

        _CORE_SCHEMA_INDEXES = [
            Index("ix_opt_sys_user_roles_role_user", UserRolesModel.role_id, UserRolesModel.user_id),
            Index("ix_opt_sys_role_menus_menu_role", RoleMenusModel.menu_id, RoleMenusModel.role_id),
        ]

    from app.core.modules import get_modules, resolve_entrypoint

    module_indexes = [
        index
        for module in get_modules()
        if module.schema_indexes
        for index in resolve_entrypoint(module.schema_indexes)()
    ]

    return [*_CORE_SCHEMA_INDEXES, *module_indexes]


async def ensure_schema_indexes() -> None:
    """为已有数据库幂等补齐缺失的核心复合索引。

    ``metadata.create_all`` 不会为已存在的表补建索引，因此启动时单独处理
    骨架数据库以及尚无已纳入版本管理的 Alembic 版本的部署。
    """
    indexes = _get_schema_indexes()

    async with async_engine.begin() as connection:

        def create_existing_indexes(sync_connection) -> None:
            table_names = set(inspect(sync_connection).get_table_names())
            for index in indexes:
                if index.table is not None and index.table.name in table_names:
                    index.create(sync_connection, checkfirst=True)

        await connection.run_sync(create_existing_indexes)


async def drop_tables() -> None:
    """删除数据库表（根据 ORM metadata）。"""
    async with async_engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.drop_all)


async def redis_connect(app: FastAPI, status: bool) -> Redis | None:
    """创建或关闭Redis连接。

    Args:
        app (FastAPI): FastAPI应用实例。
        status (bool): 连接状态,True为创建连接,False为关闭连接。

    Returns:
        Redis | None: Redis连接实例,如果连接失败则返回None。
    """
    if not settings.REDIS_ENABLE:
        raise CustomException(
            msg="请先开启Redis连接",
            data="请启用 app/core/config.py: REDIS_ENABLE",
        )

    if status:
        try:
            rd = await Redis.from_url(
                url=settings.REDIS_URI,
                encoding="utf-8",
                decode_responses=True,
                health_check_interval=20,
                max_connections=settings.POOL_SIZE,
                socket_timeout=settings.POOL_TIMEOUT,
            )
            app.state.redis = rd
            if await rd.ping():  # pyright: ignore[reportGeneralTypeIssues]
                return rd
        except exceptions.AuthenticationError as e:
            logger.error(f"❌ 数据库 Redis 认证失败: {e}")
            raise
        except exceptions.TimeoutError as e:
            logger.error(f"❌ 数据库 Redis 连接超时: {e}")
            raise
        except exceptions.RedisError as e:
            logger.error(f"❌ 数据库 Redis 连接错误: {e}")
            raise
    else:
        await app.state.redis.close()
        logger.info("✅️ Redis连接已关闭")


def dialect_supports_skip_locked(dialect: Any) -> bool:
    """判断给定 SQLAlchemy 方言是否支持 ``FOR UPDATE SKIP LOCKED``。"""
    dialect_name = str(getattr(dialect, "name", "") or "").lower()
    version = getattr(dialect, "server_version_info", None)
    if dialect_name == "postgresql":
        return version is None or tuple(version) >= (9, 5)
    if dialect_name == "mysql":
        if version is None:
            return False
        is_mariadb = bool(getattr(dialect, "is_mariadb", False))
        return tuple(version) >= ((10, 6) if is_mariadb else (8, 0, 1))
    return False


async def supports_skip_locked(db: AsyncSession) -> bool:
    """基于异步会话绑定的实际数据库连接版本判断是否支持 ``SKIP LOCKED``。"""
    conn = await db.connection()
    return dialect_supports_skip_locked(conn.dialect)


async def execute_dml(db: AsyncSession | None, stmt: Executable) -> CursorResult[Any]:
    """执行 INSERT/UPDATE/DELETE 并返回 CursorResult。

    `AsyncSession.execute()` 的静态返回类型是通用的 `Result`，但增删改实际返回
    `CursorResult`，只有它带 `rowcount`；统一在这里收窄，调用方才能安全比较影响行数。

    `db` 允许传 None（后台任务的会话可能未注入），此时按未初始化处理。
    """
    if db is None:
        raise CustomException(msg="数据库会话未初始化")
    return cast("CursorResult[Any]", await db.execute(stmt))
