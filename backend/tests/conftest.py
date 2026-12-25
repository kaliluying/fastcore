"""
conftest — 模块化 API 接口测试共享 fixture。

提供:
- test_client: FastAPI TestClient 实例 (session 级复用)
- assert_route: 验证接口返回明确的预期状态码，异常直接失败
"""

import math
import os
import sys
import tempfile
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi.testclient import TestClient

# ============================================================
# 测试环境变量
# ============================================================

_TEST_DB_PATH = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name

os.environ["DATABASE_TYPE"] = "sqlite"
os.environ["DATABASE_NAME"] = _TEST_DB_PATH
os.environ["REDIS_ENABLE"] = "true"
os.environ["SECRET_KEY"] = "test-secret-key-for-backend-tests-32-chars"
os.environ["POOL_SIZE"] = "1"
os.environ["MAX_OVERFLOW"] = "1"
os.environ["MODEL_ALLOWED_HOSTS"] = "[]"
os.environ["OPENAI_BASE_URL"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_MODEL"] = ""

from app.config.setting import settings

settings.DATABASE_TYPE = "sqlite"
settings.DATABASE_NAME = _TEST_DB_PATH
settings.REDIS_ENABLE = True
settings.SECRET_KEY = "test-secret-key-for-backend-tests-32-chars"
settings.POOL_SIZE = 1
settings.MAX_OVERFLOW = 1
settings.CAPTCHA_ENABLE = False  # 测试环境关闭验证码

# ============================================================
# Mock Redis — dict 存储，支持 get/set/delete/exists/keys/ttl/expire
# 登录成功后写入的 session 数据可在后续请求中正确读取
# ============================================================

_mock_redis_store: dict[bytes | str, bytes | str] = {}
_mock_redis_sets: dict[str, set[str]] = {}
# 真实 TTL：键过期必须真的取不到，否则会话/租约/去重键的过期逻辑在测试里永远测不出问题。
_mock_redis_expiry: dict[str, float] = {}


def _as_str(value: bytes | str) -> str:
    return value.decode("utf-8", errors="ignore") if isinstance(value, bytes) else str(value)


def _expired(name: bytes | str) -> bool:
    deadline = _mock_redis_expiry.get(_as_str(name))
    if deadline is None or deadline > time.monotonic():
        return False
    _mock_redis_store.pop(name, None)
    _mock_redis_expiry.pop(_as_str(name), None)
    return True


def _set_expiry(name: bytes | str, ex: int | float | None) -> None:
    if ex:
        seconds = ex.total_seconds() if hasattr(ex, "total_seconds") else float(ex)
        _mock_redis_expiry[_as_str(name)] = time.monotonic() + seconds
    else:
        _mock_redis_expiry.pop(_as_str(name), None)


def _redis_get(name: bytes | str) -> bytes | str | None:
    if _expired(name):
        return None
    return _mock_redis_store.get(name)


async def _redis_mget(*names: bytes | str | list[bytes | str] | tuple[bytes | str, ...]) -> list[bytes | str | None]:
    if len(names) == 1 and isinstance(names[0], (list, tuple)):
        keys = names[0]
    else:
        keys = names
    return [_redis_get(k) for k in keys]


async def _redis_set(
    name: bytes | str, value: bytes | str, ex: int | float | None = None, nx: bool = False
) -> bool | None:
    if nx and _redis_get(name) is not None:
        return None
    _mock_redis_store[name] = value
    _set_expiry(name, ex)
    return True


async def _redis_incr(name: bytes) -> int:
    """Increment a mock Redis counter using the same byte representation as Redis."""
    current = _redis_get(name) or b"0"
    if isinstance(current, bytes):
        current = current.decode("utf-8")
    value = int(current) + 1
    _mock_redis_store[name] = str(value).encode("utf-8")
    return value


async def _redis_getdel(name: bytes) -> bytes | None:
    """Atomically read and remove one mock Redis value."""
    value = _redis_get(name)
    _mock_redis_store.pop(name, None)
    _mock_redis_expiry.pop(_as_str(name), None)
    return value


async def _redis_delete(*names: bytes | str) -> int:
    count = 0
    for n in names:
        if _mock_redis_store.pop(n, None) is not None:
            count += 1
        _mock_redis_expiry.pop(_as_str(n), None)
        if _mock_redis_sets.pop(_as_str(n), None) is not None:
            count += 1
    return count


def _redis_keys(pattern: bytes | str | None = None) -> list[bytes | str]:
    for key in list(_mock_redis_store):
        _expired(key)
    if pattern in (None, "*", b"*"):
        return list(_mock_redis_store.keys())
    prefix = _as_str(pattern).replace("*", "")
    return [k for k in _mock_redis_store if _as_str(k).startswith(prefix)]


async def _redis_scan_iter(match: bytes | str | None = None, **_: Any):
    for key in _redis_keys(match):
        yield key


async def _redis_sadd(name: bytes | str, *values: bytes | str) -> int:
    bucket = _mock_redis_sets.setdefault(_as_str(name), set())
    added = 0
    for v in values:
        sv = _as_str(v)
        if sv not in bucket:
            bucket.add(sv)
            added += 1
    return added


async def _redis_srem(name: bytes | str, *values: bytes | str) -> int:
    bucket = _mock_redis_sets.get(_as_str(name))
    if not bucket:
        return 0
    removed = 0
    for v in values:
        sv = _as_str(v)
        if sv in bucket:
            bucket.remove(sv)
            removed += 1
    return removed


async def _redis_smembers(name: bytes | str) -> set[str]:
    return set(_mock_redis_sets.get(_as_str(name), set()))


def _redis_exists(*names: bytes) -> int:
    return sum(1 for n in names if not _expired(n) and n in _mock_redis_store)


def _redis_ttl(name: bytes) -> int:
    if _expired(name) or name not in _mock_redis_store:
        return -2
    deadline = _mock_redis_expiry.get(_as_str(name))
    if deadline is None:
        return -1
    return max(math.ceil(deadline - time.monotonic()), 1)


async def _redis_expire(name: bytes, time: int) -> bool:
    if _expired(name) or name not in _mock_redis_store:
        return False
    _set_expiry(name, time)
    return True


async def _redis_flushall(asynchronous: bool = False) -> bool:
    _mock_redis_store.clear()
    _mock_redis_sets.clear()
    _mock_redis_expiry.clear()
    return True


async def _redis_flushdb(asynchronous: bool = False) -> bool:
    _mock_redis_store.clear()
    _mock_redis_sets.clear()
    _mock_redis_expiry.clear()
    return True


async def _redis_close() -> None:
    pass


async def _redis_aclose() -> None:
    pass


async def _redis_hmget(name: bytes, keys: list[bytes]) -> list[bytes | None]:
    return [_mock_redis_store.get(name + b":" + k) for k in keys]


async def _redis_hset(name: bytes, key: bytes, value: bytes) -> int:
    _mock_redis_store[name + b":" + key] = value
    return 1


async def _redis_hgetall(name: bytes) -> dict[bytes, bytes]:
    prefix = name + b":"
    return {k[len(prefix) :]: v for k, v in _mock_redis_store.items() if k.startswith(prefix)}


async def _redis_hdel(name: bytes, *keys: bytes) -> int:
    count = 0
    for k in keys:
        if _mock_redis_store.pop(name + b":" + k, None) is not None:
            count += 1
    return count


def _redis_info(section: str | None = None) -> dict:
    return {}


def _redis_dbsize() -> int:
    return len(_redis_keys())


_mock_redis = AsyncMock()
_mock_redis.ping = AsyncMock(return_value=True)
_mock_redis.get = AsyncMock(side_effect=_redis_get)
_mock_redis.mget = AsyncMock(side_effect=_redis_mget)
_mock_redis.set = AsyncMock(side_effect=_redis_set)
_mock_redis.incr = AsyncMock(side_effect=_redis_incr)
_mock_redis.getdel = AsyncMock(side_effect=_redis_getdel)
_mock_redis.delete = AsyncMock(side_effect=_redis_delete)
_mock_redis.keys = AsyncMock(side_effect=_redis_keys)
_mock_redis.eval = AsyncMock(side_effect=NotImplementedError)
_mock_redis.scan_iter = _redis_scan_iter
_mock_redis.sadd = AsyncMock(side_effect=_redis_sadd)
_mock_redis.srem = AsyncMock(side_effect=_redis_srem)
_mock_redis.smembers = AsyncMock(side_effect=_redis_smembers)
_mock_redis.exists = AsyncMock(side_effect=_redis_exists)
_mock_redis.ttl = AsyncMock(side_effect=_redis_ttl)
_mock_redis.expire = AsyncMock(side_effect=_redis_expire)
_mock_redis.flushall = AsyncMock(side_effect=_redis_flushall)
_mock_redis.flushdb = AsyncMock(side_effect=_redis_flushdb)
_mock_redis.close = AsyncMock(side_effect=_redis_close)
_mock_redis.aclose = AsyncMock(side_effect=_redis_aclose)
_mock_redis.hmget = AsyncMock(side_effect=_redis_hmget)
_mock_redis.hset = AsyncMock(side_effect=_redis_hset)
_mock_redis.hgetall = AsyncMock(side_effect=_redis_hgetall)
_mock_redis.hdel = AsyncMock(side_effect=_redis_hdel)
_mock_redis.info = AsyncMock(side_effect=_redis_info)
_mock_redis.dbsize = AsyncMock(side_effect=_redis_dbsize)

# RateLimiter → no-op（需匹配 FastAPI 依赖注入签名）
from fastapi_limiter.depends import RateLimiter
from starlette.requests import Request
from starlette.responses import Response


async def _noop_rate_limit(request: Request, response: Response) -> None:
    pass


ORIGINAL_RATE_LIMITER_CALL = RateLimiter.__call__
_CONFTEST_PATCHES: list[Any] = [
    patch("redis.asyncio.Redis.from_url", return_value=_mock_redis),
    patch("app.init_app.FastAPILimiter.init", new=AsyncMock()),
    patch("app.init_app.FastAPILimiter.close", new=AsyncMock()),
    patch.object(RateLimiter, "__call__", _noop_rate_limit),
]
for _patcher in _CONFTEST_PATCHES:
    _patcher.start()

# ============================================================
# 精简 lifespan — 仅做数据库初始化
# ============================================================


async def _initialize_test_app(app) -> None:
    """Initialize database state shared by a test application.

    Args:
        app: FastAPI application whose Redis state should be initialized.
    """
    from app.init_app import run_startup_migration
    from app.scripts.initialize import InitializeData

    await run_startup_migration()
    await InitializeData().init_db()
    app.state.redis = _mock_redis

    # 将 admin 密码重置为已知密码 "admin123"
    from sqlalchemy import select

    from app.api.v1.module_system.user.model import UserModel
    from app.core.database import async_db_session
    from app.utils.hash_bcrpy_util import PwdUtil

    async with async_db_session() as db:
        admin = (await db.execute(select(UserModel).where(UserModel.username == "admin"))).scalar_one_or_none()
        if admin is None:
            admin = UserModel(
                username="admin",
                name="管理员",
                password=PwdUtil.hash_password("admin123"),
                is_superuser=True,
                status=0,
                must_change_password=False,
            )
            db.add(admin)
        else:
            admin.password = PwdUtil.hash_password("admin123")
            admin.must_change_password = False
            admin.status = 0
            admin.is_superuser = True
        await db.commit()


@asynccontextmanager
async def _test_lifespan(app) -> AsyncGenerator[Any, None]:
    """Start the test application with all core modules."""
    await _initialize_test_app(app)

    yield


from main import create_app

_app = create_app()
_app.router.lifespan_context = _test_lifespan

_ai_app = create_app()
_ai_app.router.lifespan_context = _test_lifespan

# ============================================================
# Fixtures
# ============================================================


@pytest.fixture(autouse=True)
def _reset_mock_redis() -> None:
    """每个测试从干净缓存开始，避免会话/缓存/去重键跨测试泄漏。"""
    _mock_redis_store.clear()
    _mock_redis_sets.clear()
    _mock_redis_expiry.clear()


@pytest.fixture(scope="session")
def _api_client() -> TestClient:
    """session 级共享 TestClient，所有测试复用同一个 app 实例。"""
    with TestClient(_app) as c:
        yield c


@pytest.fixture(scope="session")
def ai_client() -> TestClient:
    """session 级 AI 客户端，仅供 AI 模块接口测试使用。"""
    with TestClient(_ai_app) as c:
        yield c


@pytest.fixture
def test_client(_api_client: TestClient) -> TestClient:
    """每个测试函数获取同一个 session 级 TestClient 的引用。"""
    return _api_client


@pytest.fixture
def auth_headers(_api_client: TestClient) -> dict[str, str]:
    """每个测试独立登录，避免退出登录或刷新令牌污染其他测试。"""
    resp = _api_client.post(
        "/system/auth/login",
        data={"username": "admin", "password": "admin123"},
    )
    assert resp.status_code == 200, f"admin 登录失败: {resp.text}"
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ============================================================
# 公共辅助函数
# ============================================================


def assert_route(
    test_client: TestClient,
    method: str,
    path: str,
    *,
    expected_status: int = 200,
    auth: dict[str, str] | None = None,
    **kwargs,
) -> None:
    """断言接口路由存在且返回码符合预期。

    Args:
        test_client: FastAPI TestClient 实例。
        method: HTTP 方法 (GET/POST/PUT/DELETE 等)。
        path: 接口路径。
        expected_status: 期望的 HTTP 状态码，默认要求成功 (200)。
        auth: 认证 headers（dict），传入则合并到请求头。
        **kwargs: 传递给 TestClient 请求方法的额外参数 (json/data/params/headers 等)。
    """
    headers: dict[str, str] = {}
    if auth:
        headers.update(auth)
    if "headers" in kwargs:
        headers.update(kwargs.pop("headers"))
    if headers:
        kwargs["headers"] = headers

    response = test_client.request(method, path, **kwargs)
    assert response.status_code == expected_status, (
        f"{method} {path} 期望 {expected_status}，实际 {response.status_code}"
    )


def create_user_with_permissions(
    client: TestClient,
    admin_headers: dict[str, str],
    *,
    permissions: list[str],
    prefix: str = "test",
) -> tuple[int, int, str, str]:
    """创建带指定菜单权限的测试角色和用户，返回 (user_id, role_id, username, password)。"""
    suffix = uuid4().hex[:8]
    menu_tree = client.get("/platform/menu/tree", headers=admin_headers)
    assert menu_tree.status_code == 200, menu_tree.text
    menu_ids: list[int] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            if node.get("permission") in permissions and node.get("id"):
                menu_ids.append(node["id"])
            walk(node.get("children") or [])

    walk(menu_tree.json()["data"])
    assert len(menu_ids) == len(permissions)

    role_resp = client.post(
        "/system/role/create",
        headers=admin_headers,
        json={
            "name": f"{prefix}角色{suffix}",
            "code": f"{prefix}_role_{suffix}",
            "order": 99,
            "status": 0,
            "data_scope": 1,
        },
    )
    assert role_resp.status_code == 200, role_resp.text
    role_id = role_resp.json()["data"]["id"]

    if menu_ids:
        perm_resp = client.put(
            "/system/role/permission",
            headers=admin_headers,
            json={"role_ids": [role_id], "menu_ids": menu_ids, "data_scope": 1},
        )
        assert perm_resp.status_code == 200, perm_resp.text

    username = f"{prefix}_u_{suffix}"
    password = f"Pwd@{suffix}1"
    user_resp = client.post(
        "/system/user/create",
        headers=admin_headers,
        json={
            "username": username,
            "password": password,
            "name": f"{prefix}账号{suffix}",
            "status": 0,
            "role_ids": [role_id],
        },
    )
    assert user_resp.status_code == 200, user_resp.text
    return user_resp.json()["data"]["id"], role_id, username, password


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """测试会话结束时恢复模块级补丁，避免跨进程复用或同进程后续运行污染全局状态。"""
    for patcher in reversed(_CONFTEST_PATCHES):
        patcher.stop()
