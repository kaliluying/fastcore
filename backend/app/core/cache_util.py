"""轻量 Redis 缓存工具（替代 fastapi-cache2，兼容 redis-py）。"""

import hashlib
import json
from collections.abc import Callable
from functools import wraps
from typing import Any

from redis.asyncio.client import Redis
from starlette.responses import Response

_ENABLE: bool = True
_EXPIRE: int = 300
_PREFIX: str = "fastcore-cache"
_REDIS: Redis | None = None


async def init(redis: Redis, prefix: str = "fastcore-cache", expire: int = 300, enable: bool = True) -> None:
    global _REDIS, _PREFIX, _EXPIRE, _ENABLE
    _REDIS = redis
    _PREFIX = prefix
    _EXPIRE = expire
    _ENABLE = enable


def _build_key(namespace: str, func: Callable, *args: Any, **kwargs: Any) -> str:
    # AuthSchema 携带 Session/ORM/Redis 实例，repr 含内存地址，直接入 key 会永不命中；
    # 用用户 id 区分身份，其余参数照常参与哈希。
    auth = kwargs.pop("auth", None)
    user = getattr(auth, "user", None)
    identity = getattr(user, "id", "")
    roles = tuple(
        sorted(
            role.id
            for role in (getattr(user, "roles", None) or ())
            if getattr(role, "status", None) == 0 and not getattr(role, "is_deleted", False)
        )
    )
    # 角色列表按绑定角色过滤；授权集合未变但绑定角色不同也必须换 key。
    permissions = (
        bool(getattr(user, "is_superuser", False)),
        roles,
        tuple(sorted(getattr(auth, "menu_ids", None) or ())),
        tuple(sorted((getattr(auth, "permission_map", None) or {}).items())),
    )
    qualname = getattr(func, "__qualname__", getattr(func, "__name__", repr(func)))
    raw = f"{func.__module__}:{qualname}:{identity}:{permissions}:{args}:{kwargs}"
    return f"{_PREFIX}:{namespace}:{hashlib.md5(raw.encode()).hexdigest()}"


def cache(expire: int | None = None, namespace: str = "default"):
    def decorator(func: Callable):
        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not _ENABLE or _REDIS is None:
                return await func(*args, **kwargs)
            key = _build_key(namespace, func, *args, **kwargs)
            cached = await _REDIS.get(key)
            if cached:
                data = json.loads(cached)
                return Response(
                    content=json.dumps(data, ensure_ascii=False),
                    media_type="application/json; charset=utf-8",
                    status_code=200,
                )
            result = await func(*args, **kwargs)
            # 仅缓存成功的响应，避免非 200 错误响应被缓存后按 200 重放
            if isinstance(result, Response):
                if result.status_code != 200:
                    return result
                body = result.body
            else:
                body = json.dumps(result).encode()
            await _REDIS.set(key, body, ex=expire or _EXPIRE)
            return result

        return wrapper

    return decorator


async def clear(namespace: str | None = None) -> None:
    if _REDIS is None:
        return
    pattern = f"{_PREFIX}:{namespace}:*" if namespace else f"{_PREFIX}:*"
    keys = [key async for key in _REDIS.scan_iter(match=pattern)]
    if keys:
        await _REDIS.delete(*keys)
