import json
from datetime import date, datetime
from typing import Any

from redis.asyncio.client import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.module_system.log.model import LoginLogModel
from app.api.v1.module_system.user.model import UserModel
from app.common.enums import RedisInitKeyConfig
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.redis_crud import RedisCURD
from app.core.session_store import (
    ONLINE_SESSIONS_INDEX,
    ONLINE_SESSIONS_READY,
    collect_candidate_session_ids,
    delete_session_keys,
    list_session_index_members,
    rebuild_session_index,
    remove_session_index,
    scan_session_keys,
)

from .schema import LoginRecordOutSchema, OnlineOutSchema, OnlineOverviewSchema, OnlineQueryParam

_PUBLIC_FIELDS = tuple(field for field in OnlineOutSchema.model_fields if field != "is_current")


class OnlineService:
    """在线用户管理服务层。"""

    @staticmethod
    def _decode_raw_session(raw: Any) -> dict[str, Any]:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("会话载荷必须为 JSON 对象")
        return data

    @staticmethod
    async def get_online_list(
        redis: Redis,
        search: OnlineQueryParam | None = None,
        db: AsyncSession | None = None,
        current_session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """获取在线会话列表（仅返回白名单公开字段）。"""
        members = await list_session_index_members(redis)
        ready = await RedisCURD(redis).get(ONLINE_SESSIONS_READY)
        if members is None:
            keys = await scan_session_keys(redis)
        elif not ready or not members:
            scanned = await scan_session_keys(redis)
            if scanned:
                await rebuild_session_index(redis, scanned)
            else:
                await RedisCURD(redis).set(ONLINE_SESSIONS_READY, "1")
            keys = list(dict.fromkeys(scanned + [f"{RedisInitKeyConfig.USER_SESSION.key}:{sid}" for sid in members]))
        else:
            keys = [f"{RedisInitKeyConfig.USER_SESSION.key}:{sid}" for sid in members]

        sessions = await RedisCURD(redis).mget(keys)
        online_users: list[dict[str, Any]] = []
        for key, raw in zip(keys, sessions, strict=True):
            session_id = key.split(":")[-1]
            if not raw:
                await remove_session_index(redis, session_id)
                continue
            try:
                data = OnlineService._decode_raw_session(raw)
                if not data.get("session_id"):
                    data["session_id"] = session_id
                if not data.get("user_name") and data.get("username"):
                    data["user_name"] = data["username"]
                online_users.append(data)
            except Exception:
                await delete_session_keys(redis, session_id)
                continue

        if db is not None and online_users:
            user_ids = {item.get("user_id") for item in online_users if item.get("user_id")}
            if user_ids:
                rows = (
                    await db.execute(
                        select(
                            UserModel.id,
                            UserModel.name,
                            UserModel.username,
                            UserModel.mobile,
                            UserModel.email,
                            UserModel.avatar,
                            UserModel.status,
                            UserModel.is_superuser,
                        ).where(
                            UserModel.id.in_(user_ids),
                            UserModel.is_deleted.is_(False),
                        )
                    )
                ).all()
                user_map = {row.id: row for row in rows}
            else:
                user_map = {}

            cleaned: list[dict[str, Any]] = []
            for item in online_users:
                live = user_map.get(item.get("user_id"))
                if live is None or live.status == 1:
                    sid = item.get("session_id")
                    if sid:
                        await delete_session_keys(redis, str(sid))
                    continue
                item.update(
                    {
                        "name": live.name,
                        "user_name": live.username,
                        "mobile": live.mobile,
                        "email": live.email,
                        "avatar": live.avatar,
                        "user_status": live.status,
                        "is_superuser": live.is_superuser,
                    }
                )
                cleaned.append(item)
            online_users = cleaned

        if search is not None:
            if search.name and search.name.strip():
                kw = search.name.strip().lower()
                online_users = [
                    item
                    for item in online_users
                    if kw in str(item.get("name") or "").lower() or kw in str(item.get("user_name") or "").lower()
                ]
            if search.ipaddr and search.ipaddr.strip():
                kw = search.ipaddr.strip()
                online_users = [item for item in online_users if kw in str(item.get("ipaddr") or "")]
            if search.login_location and search.login_location.strip():
                kw = search.login_location.strip().lower()
                online_users = [item for item in online_users if kw in str(item.get("login_location") or "").lower()]

        online_users.sort(key=lambda item: str(item.get("login_time") or ""), reverse=True)

        result: list[dict[str, Any]] = []
        for item in online_users:
            projected = {field: item.get(field) for field in _PUBLIC_FIELDS}
            projected["is_current"] = bool(current_session_id and projected.get("session_id") == current_session_id)
            result.append(projected)
        return result

    @staticmethod
    async def get_current_user_sessions(
        redis: Redis,
        user_id: int,
        db: AsyncSession | None = None,
        current_session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """获取当前用户的全部在线会话。"""
        all_online = await OnlineService.get_online_list(
            redis=redis,
            db=db,
            current_session_id=current_session_id,
        )
        return [item for item in all_online if item.get("user_id") == user_id]

    @staticmethod
    async def delete_online(redis: Redis, session_id: str) -> None:
        """强制下线指定会话，不存在时返回 404。"""
        session_exists = await RedisCURD(redis).exists(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}")
        token_exists = await RedisCURD(redis).exists(f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}")
        if not session_exists and not token_exists:
            await remove_session_index(redis, session_id)
            raise CustomException(msg="会话不存在或已下线", status_code=404)

        await delete_session_keys(redis, session_id)
        logger.info("强制下线用户会话: {}", session_id)

    @staticmethod
    async def delete_current_user_session(redis: Redis, user_id: int, session_id: str) -> None:
        """当前用户主动下线自己的指定会话，禁止跨账号操作。"""
        raw = await RedisCURD(redis).get(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}")
        if not raw:
            await remove_session_index(redis, session_id)
            raise CustomException(msg="会话不存在或已下线", status_code=404)
        try:
            session_data = OnlineService._decode_raw_session(raw)
        except Exception:
            await delete_session_keys(redis, session_id)
            raise CustomException(msg="会话不存在或已下线", status_code=404) from None

        if session_data.get("user_id") != user_id:
            raise CustomException(msg="会话不存在或无权操作", status_code=404)

        await delete_session_keys(redis, session_id)
        logger.info("用户主动下线设备会话: user_id={}, session_id={}", user_id, session_id)

    @staticmethod
    async def revoke_user_sessions(
        redis: Redis,
        user_id: int,
        *,
        exclude_session_id: str | None = None,
    ) -> int:
        """清理指定用户的全部（或除当前外）在线会话及索引。"""
        candidate_ids = await collect_candidate_session_ids(redis, user_id)
        if not candidate_ids:
            return 0

        keys = [f"{RedisInitKeyConfig.USER_SESSION.key}:{sid}" for sid in candidate_ids]
        raw_values = await RedisCURD(redis).mget(keys)
        revoked = 0
        for sid, raw in zip(candidate_ids, raw_values, strict=True):
            if exclude_session_id and sid == exclude_session_id:
                continue
            if not raw:
                await remove_session_index(redis, sid)
                continue
            try:
                data = OnlineService._decode_raw_session(raw)
            except Exception:
                continue
            if data.get("user_id") == user_id:
                await delete_session_keys(redis, sid, user_id=user_id)
                revoked += 1
        return revoked

    @staticmethod
    async def clear_online(redis: Redis, *, exclude_session_id: str | None = None) -> int:
        """批量强制下线真实存活的在线会话，可选保留当前会话。"""
        target_ids = await collect_candidate_session_ids(redis)
        keys = [f"{RedisInitKeyConfig.USER_SESSION.key}:{sid}" for sid in target_ids]
        raw_values = await RedisCURD(redis).mget(keys) if keys else []

        cleared_count = 0
        for sid, raw in zip(target_ids, raw_values, strict=True):
            if exclude_session_id and sid == exclude_session_id:
                continue
            await delete_session_keys(redis, sid)
            if raw:
                cleared_count += 1

        if exclude_session_id is None:
            await RedisCURD(redis).delete(ONLINE_SESSIONS_INDEX, ONLINE_SESSIONS_READY)
            await RedisCURD(redis).clear(f"{ONLINE_SESSIONS_INDEX}:user:*")
            await RedisCURD(redis).clear(f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:*")
            await RedisCURD(redis).clear(f"{RedisInitKeyConfig.REFRESH_TOKEN.key}:*")
            await RedisCURD(redis).clear(f"{RedisInitKeyConfig.USER_SESSION.key}:*")

        logger.info(
            "批量强制下线会话完成，共清理 {} 条会话 (exclude_current={})",
            cleared_count,
            bool(exclude_session_id),
        )
        return cleared_count

    @staticmethod
    async def get_overview(db: AsyncSession, redis: Redis) -> OnlineOverviewSchema:
        """获取在线概览统计（活跃会话来自 Redis，今日登录来自登录日志）。"""
        sessions = await OnlineService.get_online_list(redis=redis, db=db)
        online_users = len({item.get("user_id") for item in sessions if item.get("user_id")})

        today_start = datetime.combine(date.today(), datetime.min.time())
        base_filter = (
            LoginLogModel.is_deleted.is_(False),
            LoginLogModel.created_time >= today_start,
        )

        today_login_count = (
            await db.execute(select(func.count()).select_from(LoginLogModel).where(*base_filter))
        ).scalar() or 0
        today_unique_users = (
            await db.execute(
                select(func.count(func.distinct(LoginLogModel.username)))
                .select_from(LoginLogModel)
                .where(*base_filter, LoginLogModel.status == 1)
            )
        ).scalar() or 0
        today_failed_count = (
            await db.execute(
                select(func.count()).select_from(LoginLogModel).where(*base_filter, LoginLogModel.status == 2)
            )
        ).scalar() or 0

        return OnlineOverviewSchema(
            online_sessions=len(sessions),
            online_users=online_users,
            today_login_count=int(today_login_count),
            today_unique_users=int(today_unique_users),
            today_failed_count=int(today_failed_count),
        )

    @staticmethod
    async def get_login_records(
        db: AsyncSession,
        *,
        page_no: int,
        page_size: int,
        username: str | None = None,
    ) -> tuple[list[LoginRecordOutSchema], int]:
        """分页获取近期登录记录（按登录时间倒序）。"""
        conditions = [LoginLogModel.is_deleted.is_(False)]
        if username and username.strip():
            conditions.append(LoginLogModel.username.like(f"%{username.strip()}%"))

        total = int(
            (await db.execute(select(func.count()).select_from(LoginLogModel).where(*conditions))).scalar() or 0
        )
        rows = (
            (
                await db.execute(
                    select(LoginLogModel)
                    .where(*conditions)
                    .order_by(LoginLogModel.created_time.desc(), LoginLogModel.id.desc())
                    .offset((page_no - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        items = [
            LoginRecordOutSchema(
                id=row.id,
                username=row.username,
                status=row.status,
                login_ip=row.login_ip,
                login_location=row.login_location,
                request_os=row.request_os,
                request_browser=row.request_browser,
                msg=row.msg,
                created_time=row.created_time,
            )
            for row in rows
        ]
        return items, total
