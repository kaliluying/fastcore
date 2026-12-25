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
    changed = SimpleNamespace(
        user=SimpleNamespace(id=7), db=object(), redis=object(), menu_ids={1}, permission_map={"a:b:c": 1}
    )
    assert cache_util._build_key("menu", endpoint, auth=changed) != cache_util._build_key(
        "menu", endpoint, auth=auth(7)
    )
    role_a = SimpleNamespace(id=11, status=0, is_deleted=False)
    role_b = SimpleNamespace(id=12, status=0, is_deleted=False)

    def bound(*roles: SimpleNamespace) -> SimpleNamespace:
        return SimpleNamespace(user=SimpleNamespace(id=7, roles=list(roles)), db=object(), redis=object())

    assert cache_util._build_key("role", endpoint, auth=bound(role_a)) != cache_util._build_key(
        "role", endpoint, auth=bound(role_b)
    )
    assert cache_util._build_key("role", endpoint, auth=bound(role_a)) == cache_util._build_key(
        "role", endpoint, auth=bound(role_a, SimpleNamespace(id=99, status=1))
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


async def test_cache_skips_non_200_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    """非 200 的 Response 不得被缓存，避免后续请求被按 HTTP 200 重放。"""
    from fastapi.responses import JSONResponse

    store: dict[str, bytes] = {}

    class FakeRedis:
        async def get(self, key: str) -> bytes | None:
            return store.get(key)

        async def set(self, key: str, value: bytes, ex: int | None = None) -> None:
            store[key] = value

    monkeypatch.setattr(cache_util, "_REDIS", FakeRedis())
    calls = 0

    @cache_util.cache(namespace="status-check")
    async def endpoint(*, auth: object) -> JSONResponse:
        nonlocal calls
        calls += 1
        return JSONResponse(content={"code": -1, "msg": "err"}, status_code=500)

    admin = SimpleNamespace(user=SimpleNamespace(id=1), db=object())
    first = await endpoint(auth=admin)
    second = await endpoint(auth=admin)
    assert first.status_code == 500
    assert second.status_code == 500
    assert calls == 2
    assert store == {}


async def test_menu_and_role_write_controllers_clear_cache_after_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """菜单与角色写接口必须在事务提交后再清缓存，避免提交前并发读回填旧数据。"""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.api.v1.module_platform.menu import controller as menu_controller
    from app.api.v1.module_system.role import controller as role_controller
    from app.core.base_schema import AuthSchema

    cleared: list[str | None] = []

    async def fake_clear(namespace: str | None = None) -> None:
        cleared.append(namespace)

    async def fake_delete(self, ids: list[int]) -> None:
        return None

    monkeypatch.setattr(cache_util, "clear", fake_clear)
    monkeypatch.setattr(menu_controller.MenuService, "delete", fake_delete)
    monkeypatch.setattr(role_controller.RoleService, "delete", fake_delete)

    db = AsyncSession()
    db.info["_managed_by_db_getter"] = True
    auth = AuthSchema(db=db, user=SimpleNamespace(id=1, is_superuser=True))

    await menu_controller.delete_obj_controller(ids=[1], auth=auth)
    await role_controller.delete_role_controller(ids=[2], auth=auth)
    assert cleared == []
    callbacks = db.info.pop("_after_commit", [])
    assert len(callbacks) == 2
    for callback in callbacks:
        await callback()
    assert cleared == ["menu", "role"]
