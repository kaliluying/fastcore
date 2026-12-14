"""缓存键与测试 Redis 替身的行为回归。"""

import time
from types import SimpleNamespace

import conftest
import pytest

from app.core import cache_util


def test_cache_key_ignores_runtime_objects_but_keeps_user_identity() -> None:
    async def endpoint(auth: object) -> None: ...

    def auth(user_id: int) -> SimpleNamespace:
        return SimpleNamespace(user=SimpleNamespace(id=user_id), db=object(), redis=object())

    assert cache_util._build_key("menu", endpoint, auth=auth(7)) == cache_util._build_key(
        "menu", endpoint, auth=auth(7)
    )
    assert cache_util._build_key("menu", endpoint, auth=auth(7)) != cache_util._build_key(
        "menu", endpoint, auth=auth(8)
    )


async def test_cache_serves_per_user_without_leaking(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[str, bytes] = {}

    class FakeRedis:
        async def get(self, key: str) -> bytes | None:
            return store.get(key)

        async def set(self, key: str, value: bytes, ex: int | None = None) -> None:
            store[key] = value

    monkeypatch.setattr(cache_util, "_REDIS", FakeRedis())
    calls: list[int] = []

    @cache_util.cache(namespace="t")
    async def endpoint(*, auth: object) -> dict[str, int]:
        calls.append(1)
        return {"n": len(calls)}

    admin = SimpleNamespace(user=SimpleNamespace(id=1), db=object())
    other = SimpleNamespace(user=SimpleNamespace(id=2), db=object())
    await endpoint(auth=admin)
    await endpoint(auth=admin)
    await endpoint(auth=other)
    assert len(calls) == 2


def test_mock_redis_honors_ttl() -> None:
    """替身必须真的过期，否则会话/租约/去重键的 TTL 缺陷在测试里永远暴露不出来。"""
    key = "ttl-probe"
    conftest._mock_redis_store[key] = "1"
    conftest._set_expiry(key, 0.01)
    assert conftest._redis_get(key) == "1"
    time.sleep(0.02)
    assert conftest._redis_get(key) is None
    assert conftest._redis_ttl(key) == -2

    conftest._mock_redis_store[key] = "2"
    assert conftest._redis_ttl(key) == -1
    conftest._mock_redis_store.clear()
