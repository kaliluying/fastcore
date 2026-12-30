"""Tests for P0/P1 rate limiting, Retry-After header propagation, Redis fallback, and login IP limit."""

import asyncio
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from fastapi import Depends, FastAPI
from starlette.requests import Request
from starlette.routing import Route

from app import init_app
from app.api.v1.module_system.auth import service as auth_service
from app.config.setting import settings
from app.core import http_limit
from app.core.exceptions import CustomException, handle_exception
from app.core.http_limit import (
    BoundedWindowLimiter,
    RateLimiter,
    close_rate_limiter,
    http_limit_callback,
    init_rate_limiter,
    rate_limit_identifier,
    reset_memory_fallback,
)
from app.core.request_context import RequestContext


def _make_request(
    *,
    method: str = "GET",
    path: str = "/items/123",
    client_ip: str = "198.51.100.10",
    forwarded_for: str | None = None,
    route_path: str | None = None,
    user_id: int | None = None,
) -> Request:
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode("ascii")))
    scope: dict = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "client": (client_ip, 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    if route_path is not None:
        scope["route"] = Route(route_path, endpoint=lambda _: None)
    request = Request(scope)
    if user_id is not None:
        request.state.ctx = RequestContext(user_id=user_id)
    return request


@pytest.fixture(autouse=True)
def _clean_memory_fallback():
    reset_memory_fallback()
    yield
    reset_memory_fallback()


async def test_custom_exception_handler_propagates_retry_after_header_without_leaking_data():
    app = FastAPI()
    handle_exception(app)

    @app.get("/limited")
    async def limited():
        http_limit_callback(None, None, 2500)  # type: ignore[arg-type]

    @app.get("/upload-err")
    async def upload_err():
        raise CustomException(msg="文件名包含非法字符", data="../secret/raw_filename.txt", status_code=400)

    @app.get("/db-err")
    async def db_err():
        raise CustomException(
            msg="请先开启数据库连接",
            data="请启用 app/config/setting.py: SQL_DB_ENABLE",
            status_code=500,
        )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_limited = await client.get("/limited")
        assert r_limited.status_code == 429
        assert r_limited.headers["retry-after"] == "3"
        assert r_limited.json()["data"] is None

        r_upload = await client.get("/upload-err")
        assert r_upload.status_code == 400
        assert r_upload.json()["data"] is None
        assert "raw_filename" not in r_upload.text

        r_db = await client.get("/db-err")
        assert r_db.status_code == 500
        assert r_db.json()["data"] is None
        assert "SQL_DB_ENABLE" not in r_db.text


@pytest.mark.asyncio
async def test_rate_limit_identifier_uses_route_template_and_verified_user_id(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])

    req_a = _make_request(path="/items/1", route_path="/items/{item_id}", client_ip="10.0.0.1", forwarded_for="203.0.113.5")
    req_b = _make_request(path="/items/999", route_path="/items/{item_id}", client_ip="10.0.0.1", forwarded_for="203.0.113.5")
    assert await rate_limit_identifier(req_a) == "ip:203.0.113.5:/items/{item_id}"
    assert await rate_limit_identifier(req_b) == "ip:203.0.113.5:/items/{item_id}"

    req_spoof = _make_request(path="/items/1", route_path="/items/{item_id}", client_ip="198.51.100.77", forwarded_for="203.0.113.5")
    assert await rate_limit_identifier(req_spoof) == "ip:198.51.100.77:/items/{item_id}"

    req_user = _make_request(path="/items/1", route_path="/items/{item_id}", client_ip="198.51.100.77", user_id=42)
    assert await rate_limit_identifier(req_user) == "user:42:/items/{item_id}"


def _restore_real_rate_limiter_call(monkeypatch) -> None:
    conftest_mod = sys.modules.get("conftest") or sys.modules.get("tests.conftest")
    real_call = getattr(conftest_mod, "ORIGINAL_RATE_LIMITER_CALL", None) if conftest_mod else None
    assert real_call is not None, "ORIGINAL_RATE_LIMITER_CALL must be captured by conftest"
    monkeypatch.setattr(RateLimiter, "__call__", real_call)


class _FakeLuaRedis:
    """实现 pyrate-limiter RedisBucket 所需的 script_load / evalsha / zremrangebyscore / expire / eval 子集。"""

    def __init__(self) -> None:
        self.buckets: dict[str, list[tuple[int, str]]] = {}
        self.ttls: dict[str, int] = {}
        self.loaded_scripts: dict[str, str] = {}
        self.leak_calls: int = 0
        self.counters: dict[str, int] = {}
        self.eval_calls: int = 0

    async def script_load(self, script: str) -> str:
        sha = f"sha-{len(self.loaded_scripts) + 1}"
        self.loaded_scripts[sha] = script
        return sha

    async def evalsha(self, sha: str, numkeys: int, *keys_and_args):
        assert sha in self.loaded_scripts
        key = keys_and_args[0]
        now = int(keys_and_args[1])
        space_required = int(keys_and_args[2])
        item_name = str(keys_and_args[3])
        rates_count = int(keys_and_args[4])
        entries = self.buckets.setdefault(key, [])

        for i in range(rates_count):
            offset = 5 + i * 3
            window_start = int(keys_and_args[offset])
            limit = int(keys_and_args[offset + 1])
            blocking_rank = int(keys_and_args[offset + 2])
            active = [(ts, name) for ts, name in entries if window_start <= ts <= now]
            if limit - len(active) < space_required:
                blocking_ts = -1
                if 0 <= blocking_rank < len(active):
                    blocking_ts = active[-1 - blocking_rank][0]
                return [i, blocking_ts]

        for j in range(space_required):
            entries.append((now, f"{item_name}{j + 1}"))
        return [-1, -1]

    async def zremrangebyscore(self, key: str, min_score: int, max_score: int) -> int:
        self.leak_calls += 1
        entries = self.buckets.get(key, [])
        kept = [(ts, name) for ts, name in entries if not (min_score <= ts <= max_score)]
        removed = len(entries) - len(kept)
        self.buckets[key] = kept
        return removed

    async def expire(self, key: str, seconds: int) -> bool:
        self.ttls[key] = seconds
        return True

    async def eval(self, script: str, numkeys: int, key: str, seconds_arg: str):
        assert numkeys == 1
        self.eval_calls += 1
        count = self.counters.get(key, 0) + 1
        self.counters[key] = count
        ttl = self.ttls.get(key, -1)
        if count == 1 or ttl == -1:
            ttl = int(seconds_arg)
            self.ttls[key] = ttl
        return [count, ttl]


@pytest.mark.asyncio
async def test_redis_bucket_rate_limiter_allows_then_denies_with_retry_after(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    redis = _FakeLuaRedis()
    await init_rate_limiter(redis, prefix="test:rl:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=5)

        @app.get("/ping", dependencies=[Depends(limiter)])
        async def ping():
            return {"ok": True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/ping")).status_code == 200
            assert (await client.get("/ping")).status_code == 200
            denied = await client.get("/ping")
            assert denied.status_code == 429
            assert int(denied.headers["retry-after"]) >= 1
            assert redis.ttls, "allowed requests must set TTL on Redis bucket keys"
            assert redis.leak_calls == 2, "allowed requests must call bucket.leak()"

            # 注入旧时间戳成员，验证持续放行后 leak() 清理过期成员且不无限堆积
            bucket_key = next(iter(redis.buckets))
            stale_ts = time.time_ns() // 1_000_000 - 60_000
            redis.buckets[bucket_key] = [(stale_ts, f"stale-{i}") for i in range(10)]
            assert (await client.get("/ping")).status_code == 200
            assert len(redis.buckets[bucket_key]) == 1
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_redis_outage_fail_open_for_get_and_memory_fallback_for_writes(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    broken_redis = SimpleNamespace(
        script_load=AsyncMock(return_value="fakehash"),
        evalsha=AsyncMock(side_effect=ConnectionError("redis down")),
        expire=AsyncMock(side_effect=ConnectionError("redis down")),
    )
    await init_rate_limiter(broken_redis, prefix="test:rl:")
    try:
        app = FastAPI()
        handle_exception(app)
        read_limiter = RateLimiter(times=1, seconds=10)
        write_limiter = RateLimiter(times=2, seconds=10)

        @app.get("/data", dependencies=[Depends(read_limiter)])
        async def get_data():
            return {"ok": True}

        @app.post("/data", dependencies=[Depends(write_limiter)])
        async def post_data():
            return {"ok": True}

        @app.get("/sensitive", dependencies=[Depends(RateLimiter(times=1, seconds=10, fallback="memory"))])
        async def get_sensitive():
            return {"ok": True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # GET 请求在 Redis 故障时 fail-open
            assert (await client.get("/data")).status_code == 200
            assert (await client.get("/data")).status_code == 200
            assert (await client.get("/data")).status_code == 200

            # POST 写请求切换进程内有界内存兜底计数，超限返回 429 + Retry-After
            assert (await client.post("/data")).status_code == 200
            assert (await client.post("/data")).status_code == 200
            denied = await client.post("/data")
            assert denied.status_code == 429
            assert int(denied.headers["retry-after"]) >= 1

            # 显式 fallback="memory" 的读请求也走内存兜底
            assert (await client.get("/sensitive")).status_code == 200
            denied_sensitive = await client.get("/sensitive")
            assert denied_sensitive.status_code == 429
            assert int(denied_sensitive.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()


def test_bounded_window_limiter_enforces_max_keys():
    limiter = BoundedWindowLimiter(max_keys=5)
    for i in range(50):
        allowed, _ = limiter.hit(f"key-{i}", times=1, seconds=60)
        assert allowed is True
    assert len(limiter) <= 5


@pytest.mark.asyncio
async def test_login_ip_rate_limit_blocks_21st_attempt_across_accounts(monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_TIMES", 20)
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_SECONDS", 900)
    redis = FakeAsyncRedis(decode_responses=True)
    try:
        for i in range(20):
            await auth_service._enforce_login_ip_rate_limit(redis, "198.51.100.42")
            # 确认 Redis key 为 SHA-256 哈希，不暴露明文 IP
            assert f"auth:login:ip-rate:{auth_service._login_digest('198.51.100.42')}" == auth_service._login_ip_rate_key(
                "198.51.100.42"
            )
            assert i < 20
        with pytest.raises(CustomException) as exc_info:
            await auth_service._enforce_login_ip_rate_limit(redis, "198.51.100.42")
        assert exc_info.value.status_code == 429
        assert exc_info.value.headers is not None
        assert int(exc_info.value.headers["Retry-After"]) >= 1
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_login_ip_rate_limit_uses_memory_fallback_when_redis_fails(monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_TIMES", 2)
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_SECONDS", 60)
    broken_redis = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("redis down")))
    await auth_service._enforce_login_ip_rate_limit(broken_redis, "203.0.113.99")
    await auth_service._enforce_login_ip_rate_limit(broken_redis, "203.0.113.99")
    with pytest.raises(CustomException) as exc_info:
        await auth_service._enforce_login_ip_rate_limit(broken_redis, "203.0.113.99")
    assert exc_info.value.status_code == 429
    assert exc_info.value.headers is not None
    assert int(exc_info.value.headers["Retry-After"]) >= 1
    # 确认没有留下未关闭的引用
    assert http_limit._redis_client is None


@pytest.mark.asyncio
async def test_init_app_registers_rate_limiter_and_exempts_health_router(monkeypatch):
    app = FastAPI()
    app.state.redis = FakeAsyncRedis(decode_responses=True)
    init_app.register_routers(app)
    await app.state.redis.aclose()
    route_entries: list[tuple[str, list]] = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            route_entries.extend((ctx.path, list(ctx.dependencies)) for ctx in route.effective_route_contexts())
        elif hasattr(route, "path"):
            route_entries.append((route.path, list(getattr(route, "dependencies", []))))
    health_routes = [(path, deps) for path, deps in route_entries if path.startswith("/common/health")]
    assert health_routes
    for _path, deps in health_routes:
        assert not any(isinstance(getattr(dep, "dependency", None), RateLimiter) for dep in deps)


def test_http_limit_callback_zero_expire_returns_at_least_one_second():
    with pytest.raises(CustomException) as exc:
        http_limit_callback(None, None, 0)  # type: ignore[arg-type]
    assert exc.value.data == {"Retry-After": "1"}
    assert exc.value.headers == {"Retry-After": "1"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "fallback", "expected_third_status"),
    [
        ("HEAD", "auto", 200),
        ("OPTIONS", "auto", 200),
        ("PUT", "auto", 429),
        ("PATCH", "auto", 429),
        ("DELETE", "auto", 429),
        ("POST", "fail_open", 200),
    ],
)
async def test_redis_outage_fallback_matrix(monkeypatch, method: str, fallback: str, expected_third_status: int):
    _restore_real_rate_limiter_call(monkeypatch)
    broken_redis = SimpleNamespace(
        script_load=AsyncMock(return_value="fakehash"),
        evalsha=AsyncMock(side_effect=ConnectionError("redis down")),
        expire=AsyncMock(side_effect=ConnectionError("redis down")),
    )
    await init_rate_limiter(broken_redis, prefix="test:rl:matrix:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10, fallback=fallback)  # type: ignore[arg-type]

        @app.api_route("/op", methods=[method], dependencies=[Depends(limiter)])
        async def op():
            return {"ok": True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.request(method, "/op")).status_code == 200
            assert (await client.request(method, "/op")).status_code == 200
            third = await client.request(method, "/op")
            assert third.status_code == expected_third_status
            if expected_third_status == 429:
                assert int(third.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_concurrent_requests_and_distinct_identifier_isolation(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])
    redis = _FakeLuaRedis()
    await init_rate_limiter(redis, prefix="test:rl:conc:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10)

        @app.get("/shared", dependencies=[Depends(limiter)])
        async def shared():
            return {"ok": True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 同一可信 IP 并发 4 次，仅 2 次放行，2 次 429
            def make_client_ip(ip: str):
                async def _id(request: Request) -> str:
                    return f"ip:{ip}:/shared"

                return _id

            monkeypatch.setattr(limiter, "identifier", make_client_ip("203.0.113.1"))
            results = await asyncio.gather(*[client.get("/shared") for _ in range(4)])
            statuses = sorted(r.status_code for r in results)
            assert statuses == [200, 200, 429, 429]

            # 另一个 IP 拥有独立桶，不受影响
            monkeypatch.setattr(limiter, "identifier", make_client_ip("203.0.113.2"))
            other = await client.get("/shared")
            assert other.status_code == 200
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_authenticate_user_enforces_ip_rate_limit_before_db_and_heals_ttl(monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_TIMES", 2)
    monkeypatch.setattr(settings, "LOGIN_IP_RATE_LIMITER_SECONDS", 900)
    redis = _FakeLuaRedis()
    key = auth_service._login_ip_rate_key("198.51.100.88")
    # 模拟遗留 ttl == -1 的永久键，验证 Lua 原子路径自动修复 TTL
    redis.counters[key] = 1
    redis.ttls[key] = -1

    db = SimpleNamespace(execute=AsyncMock(side_effect=AssertionError("DB must not be hit when IP is rate limited")))
    req = _make_request(method="POST", path="/system/auth/login", client_ip="198.51.100.88")
    form = SimpleNamespace(username="any-user", password="wrong", captcha_key=None, captcha=None, login_type="PC端")

    monkeypatch.setattr(
        auth_service.IpLocalUtil,
        "resolve_location_for_log",
        AsyncMock(side_effect=AssertionError("location lookup must not run before IP rate limit")),
    )
    # 第 2 次（遗留 count=1 -> 2）放行并自愈 TTL，此时才进入后续逻辑；直接测 _enforce 验证原子自愈
    await auth_service._enforce_login_ip_rate_limit(redis, "198.51.100.88")
    assert redis.eval_calls == 1
    assert 0 < redis.ttls[key] <= 900

    # 第 3 次经由 LoginService.authenticate_user 触发 429，且不触达 DB 或 IP 归属地查询
    with pytest.raises(CustomException) as exc_info:
        await auth_service.LoginService.authenticate_user(
            request=req,
            redis=redis,  # type: ignore[arg-type]
            login_form=form,  # type: ignore[arg-type]
            db=db,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 429
    assert exc_info.value.headers is not None
    assert 0 < int(exc_info.value.headers["Retry-After"]) <= 900
    assert redis.eval_calls == 2


@pytest.mark.asyncio
async def test_auto_head_route_skips_operation_log_and_respects_read_rate_limit(monkeypatch):
    from fastapi import APIRouter

    from app.core import router_class

    assert "HEAD" not in settings.OPERATION_RECORD_METHOD
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(router_class.settings, "OPERATION_LOG_RECORD", True)
    writer = AsyncMock()
    monkeypatch.setattr(router_class, "_write_operation_log_async", writer)

    redis = _FakeLuaRedis()
    await init_rate_limiter(redis, prefix="test:rl:head:")
    try:
        app = FastAPI()
        handle_exception(app)
        router = APIRouter(route_class=router_class.OperationLogRoute, dependencies=[Depends(RateLimiter(times=1, seconds=10))])

        @router.get("/probe")
        async def probe():
            return {"ok": True}

        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await client.head("/probe")
            assert first.status_code == 200
            assert first.content == b""
            assert writer.await_count == 0

            # 正常情况下受限流约束（第 2 次触发 429 且透传 Retry-After）
            limited = await client.head("/probe")
            assert limited.status_code == 429
            assert int(limited.headers["retry-after"]) >= 1
            assert writer.await_count == 0
    finally:
        await close_rate_limiter()

    # Redis 故障时 HEAD 属于只读方法，按 fail-open 放行且仍不写操作日志
    broken_redis = SimpleNamespace(
        script_load=AsyncMock(return_value="fakehash"),
        evalsha=AsyncMock(side_effect=ConnectionError("redis down")),
        expire=AsyncMock(side_effect=ConnectionError("redis down")),
    )
    await init_rate_limiter(broken_redis, prefix="test:rl:head:down:")
    try:
        app = FastAPI()
        handle_exception(app)
        router = APIRouter(route_class=router_class.OperationLogRoute, dependencies=[Depends(RateLimiter(times=1, seconds=10))])

        @router.get("/probe")
        async def probe():
            return {"ok": True}

        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.head("/probe")).status_code == 200
            assert (await client.head("/probe")).status_code == 200
            assert writer.await_count == 0
    finally:
        await close_rate_limiter()
