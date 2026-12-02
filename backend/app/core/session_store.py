from redis.asyncio.client import Redis

from app.common.enums import RedisInitKeyConfig
from app.core.logger import logger
from app.core.redis_crud import RedisCURD

ONLINE_SESSIONS_INDEX = RedisInitKeyConfig.ONLINE_SESSIONS.key
ONLINE_SESSIONS_READY = f"{ONLINE_SESSIONS_INDEX}:ready"


async def list_session_index_members(redis: Redis) -> list[str] | None:
    """读取在线会话索引成员；索引不可用时返回 None 以回退 SCAN。"""
    try:
        values = await redis.smembers(ONLINE_SESSIONS_INDEX)
    except (AttributeError, TypeError):
        return None
    except Exception:
        logger.exception("读取在线会话索引失败，回退 SCAN")
        return None
    return [v.decode("utf-8", errors="ignore") if isinstance(v, bytes) else str(v) for v in (values or [])]


async def add_session_index(redis: Redis, *session_ids: str) -> None:
    """将活跃会话编号写入在线索引集合。"""
    ids = [sid for sid in session_ids if sid]
    if not ids:
        return
    try:
        await redis.sadd(ONLINE_SESSIONS_INDEX, *ids)
    except (AttributeError, TypeError):
        pass
    except Exception:
        logger.exception("写入在线会话索引失败（不影响登录）")


async def remove_session_index(redis: Redis, *session_ids: str) -> None:
    """从在线索引集合移除会话编号。"""
    ids = [sid for sid in session_ids if sid]
    if not ids:
        return
    try:
        await redis.srem(ONLINE_SESSIONS_INDEX, *ids)
    except (AttributeError, TypeError):
        pass
    except Exception:
        logger.exception("移除在线会话索引失败（不影响会话操作）")


async def scan_session_keys(redis: Redis) -> list[str]:
    """扫描当前所有在线用户会话键。"""
    return await RedisCURD(redis).scan_keys(f"{RedisInitKeyConfig.USER_SESSION.key}:*")


async def rebuild_session_index(redis: Redis, keys: list[str]) -> None:
    """按扫描到的会话键重建在线索引与就绪标记。"""
    ids = [key.split(":")[-1] for key in keys]
    await add_session_index(redis, *ids)
    await RedisCURD(redis).set(ONLINE_SESSIONS_READY, "1")


async def collect_candidate_session_ids(redis: Redis) -> list[str]:
    """汇总索引成员与真实扫描到的会话编号。"""
    members = await list_session_index_members(redis) or []
    scanned_keys = await scan_session_keys(redis)
    scanned_ids = [key.split(":")[-1] for key in scanned_keys]
    return list(dict.fromkeys(members + scanned_ids))


async def delete_session_keys(redis: Redis, session_id: str) -> None:
    """删除单个会话关联的全部 Redis 键及在线索引。"""
    await remove_session_index(redis, session_id)
    await RedisCURD(redis).delete(
        f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}",
        f"{RedisInitKeyConfig.REFRESH_TOKEN.key}:{session_id}",
        f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}",
    )
