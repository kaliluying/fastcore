"""鉴权权限缓存。

仅缓存用户角色聚合后的 ``permission_map`` 与 ``menu_ids``；
用户启用状态、密码指纹和数据范围仍实时校验。
所有用户角色、角色授权、菜单及状态写操作均应调用 ``clear_permission_cache``。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from redis.asyncio.client import Redis

from app.core.logger import logger
from app.core.redis_crud import RedisCURD

_PREFIX = "auth:permission:"
_TTL_SECONDS = 300
_MENUS_CACHE_KEY = "auth:menus:active"
_MENUS_TTL_SECONDS = 300


async def get_permission_cache(redis: Redis, user_id: int) -> tuple[dict[str, int], frozenset[int]] | None:
    """读取用户权限缓存；未命中或缓存异常时返回 ``None`` 降级查库。"""
    try:
        raw = await RedisCURD(redis).get(f"{_PREFIX}{user_id}")
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return None
        raw_map = payload.get("permission_map", {})
        raw_menu_ids = payload.get("menu_ids", [])
        if not isinstance(raw_map, dict) or not isinstance(raw_menu_ids, list):
            return None
        permission_map = {str(key): int(val) for key, val in raw_map.items()}
        menu_ids = frozenset(int(item) for item in raw_menu_ids)
        return permission_map, menu_ids
    except Exception as exc:
        logger.warning(f"读取权限缓存失败，回退数据库: {exc}")
        return None


async def set_permission_cache(
    redis: Redis,
    user_id: int,
    permission_map: dict[str, int],
    menu_ids: Iterable[int],
) -> bool:
    """写入用户权限缓存。失败时删掉旧键，避免这次请求继续相信过期权限。"""
    key = f"{_PREFIX}{user_id}"
    try:
        payload = {
            "permission_map": permission_map,
            "menu_ids": sorted({int(mid) for mid in menu_ids}),
        }
        stored = await RedisCURD(redis).set(
            key=key,
            value=json.dumps(payload, ensure_ascii=False),
            expire=_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning(f"写入权限缓存失败: {exc}")
        stored = False
    if stored:
        return True
    try:
        await RedisCURD(redis).delete(key)
    except Exception as exc:
        logger.warning(f"清除失效权限缓存失败: {exc}")
    return False


async def get_active_menus_cache(redis: Redis | None) -> list[dict[str, Any]] | None:
    """读取全量启用菜单缓存；未命中或异常时返回 ``None`` 降级查库。"""
    if redis is None:
        return None
    try:
        raw = await RedisCURD(redis).get(_MENUS_CACHE_KEY)
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        payload = json.loads(raw)
        if not isinstance(payload, list):
            return None
        return [item for item in payload if isinstance(item, dict)]
    except Exception as exc:
        logger.warning(f"读取活跃菜单缓存失败，回退数据库: {exc}")
        return None


async def set_active_menus_cache(redis: Redis | None, menus: list[dict[str, Any]]) -> bool:
    """写入全量启用菜单缓存。"""
    if redis is None:
        return False
    try:
        return await RedisCURD(redis).set(
            key=_MENUS_CACHE_KEY,
            value=json.dumps(menus, ensure_ascii=False, default=str),
            expire=_MENUS_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning(f"写入活跃菜单缓存失败: {exc}")
        return False


async def clear_permission_cache(redis: Redis | None, user_id: int | None = None) -> None:
    """清理权限缓存；角色/菜单变更传 ``None`` 清全部（含活跃菜单缓存），单用户变更可传 ``user_id``。"""
    if redis is None:
        raise RuntimeError("权限缓存不可用，无法确认授权已撤销")
    if user_id is not None:
        await RedisCURD(redis).delete(f"{_PREFIX}{user_id}")
        return
    await RedisCURD(redis).clear(f"{_PREFIX}*", required=True)
    await RedisCURD(redis).delete(_MENUS_CACHE_KEY)
