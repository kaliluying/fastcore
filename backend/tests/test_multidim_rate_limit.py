"""Regression tests for multi-dimensional HTTP rate limiting (user + NAT IP ceiling + unauth IP)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from fastapi import Depends, FastAPI

from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core.base_schema import JWTPayloadSchema
from app.core.exceptions import handle_exception
from app.core.http_limit import (
    RateLimiter,
    close_rate_limiter,
    init_rate_limiter,
    reset_memory_fallback,
)
from app.core.security import create_access_token


class _MultiDimFakeRedis:
    """Supports both pyrate-limiter Lua bucket calls and Redis session GET."""

    def __init__(self) -> None:
        self.buckets: dict[str, list[tuple[int, str]]] = {}
        self.ttls: dict[str, int] = {}
        self.loaded_scripts: dict[str, str] = {}
        self.sessions: dict[str, str] = {}

    def register_session(self, session_id: str, user_id: int) -> None:
        self.sessions[f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"] = json.dumps({"user_id": user_id})

    async def get(self, key: str) -> str | None:
        return self.sessions.get(key)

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
        entries = self.buckets.get(key, [])
        kept = [(ts, name) for ts, name in entries if not (min_score <= ts <= max_score)]
        removed = len(entries) - len(kept)
        self.buckets[key] = kept
        return removed

    async def expire(self, key: str, seconds: int) -> bool:
        self.ttls[key] = seconds
        return True


def _restore_real_rate_limiter_call(monkeypatch) -> None:
    conftest_mod = sys.modules.get("conftest") or sys.modules.get("tests.conftest")
    real_call = getattr(conftest_mod, "ORIGINAL_RATE_LIMITER_CALL", None) if conftest_mod else None
    assert real_call is not None, "ORIGINAL_RATE_LIMITER_CALL must be captured by conftest"
    monkeypatch.setattr(RateLimiter, "__call__", real_call)


def _issue_token(session_id: str, *, is_refresh: bool = False) -> str:
    payload = JWTPayloadSchema(
        sub=session_id,
        jti=f"jti-{session_id}",
        is_refresh=is_refresh,
        exp=datetime.now(UTC) + timedelta(minutes=10),
    )
    return create_access_token(payload)


@pytest.fixture(autouse=True)
def _clean_memory_fallback():
    reset_memory_fallback()
    yield
    reset_memory_fallback()


@pytest.mark.asyncio
async def test_nat_shared_ip_different_authenticated_users_do_not_starve_each_other(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])
    redis = _MultiDimFakeRedis()
    redis.register_session("sess-u1", 101)
    redis.register_session("sess-u2", 202)
    await init_rate_limiter(redis, prefix="test:md:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10, ip_times=5)

        @app.get("/api/resource", dependencies=[Depends(limiter)])
        async def resource():
            return {"ok": True}

        tok1 = _issue_token("sess-u1")
        tok2 = _issue_token("sess-u2")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("10.0.0.1", 12345)),
            base_url="http://test",
        ) as client:
            nat_headers = {"X-Forwarded-For": "203.0.113.50"}
            assert (await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok1}"})).status_code == 200
            assert (await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok1}"})).status_code == 200
            # User 1 hits their own user bucket limit (2)
            blocked_u1 = await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok1}"})
            assert blocked_u1.status_code == 429
            assert int(blocked_u1.headers["retry-after"]) >= 1

            # User 2 behind the exact same NAT IP still gets their full quota (2)
            assert (await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok2}"})).status_code == 200
            assert (await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok2}"})).status_code == 200
            blocked_u2 = await client.get("/api/resource", headers={**nat_headers, "Authorization": f"Bearer {tok2}"})
            assert blocked_u2.status_code == 429
            assert int(blocked_u2.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_same_authenticated_user_across_ips_is_still_bound_by_user_bucket(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])
    redis = _MultiDimFakeRedis()
    redis.register_session("sess-u1", 303)
    await init_rate_limiter(redis, prefix="test:md:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10, ip_times=10)

        @app.get("/api/resource", dependencies=[Depends(limiter)])
        async def resource():
            return {"ok": True}

        tok = _issue_token("sess-u1")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("10.0.0.1", 12345)),
            base_url="http://test",
        ) as client:
            assert (await client.get("/api/resource", headers={"X-Forwarded-For": "198.51.100.1", "Authorization": f"Bearer {tok}"})).status_code == 200
            assert (await client.get("/api/resource", headers={"X-Forwarded-For": "198.51.100.2", "Authorization": f"Bearer {tok}"})).status_code == 200
            # Rotating IP does NOT bypass user bucket
            blocked = await client.get("/api/resource", headers={"X-Forwarded-For": "198.51.100.3", "Authorization": f"Bearer {tok}"})
            assert blocked.status_code == 429
            assert int(blocked.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_forged_and_refresh_tokens_cannot_bypass_unauth_ip_bucket(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])
    redis = _MultiDimFakeRedis()
    redis.register_session("sess-refresh", 404)
    await init_rate_limiter(redis, prefix="test:md:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10, ip_times=10)

        @app.get("/api/resource", dependencies=[Depends(limiter)])
        async def resource():
            return {"ok": True}

        forged_tok = jwt.encode(
            {"sub": "sess-fake", "is_refresh": False, "exp": datetime.now(UTC) + timedelta(minutes=10)},
            "wrong-secret-key-not-server-secret",
            algorithm=settings.ALGORITHM,
        )
        refresh_tok = _issue_token("sess-refresh", is_refresh=True)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("10.0.0.1", 12345)),
            base_url="http://test",
        ) as client:
            headers_ip = {"X-Forwarded-For": "203.0.113.99"}
            assert (await client.get("/api/resource", headers={**headers_ip, "Authorization": f"Bearer {forged_tok}"})).status_code == 200
            assert (await client.get("/api/resource", headers={**headers_ip, "Authorization": f"Bearer {refresh_tok}"})).status_code == 200
            # Third request (even with no token or another forged token) is blocked by the same unauth IP bucket
            blocked = await client.get("/api/resource", headers=headers_ip)
            assert blocked.status_code == 429
            assert int(blocked.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()


@pytest.mark.asyncio
async def test_single_ip_multi_account_flood_blocked_by_nat_ip_ceiling(monkeypatch):
    _restore_real_rate_limiter_call(monkeypatch)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/8"])
    redis = _MultiDimFakeRedis()
    for i in range(1, 6):
        redis.register_session(f"sess-{i}", 500 + i)
    await init_rate_limiter(redis, prefix="test:md:")
    try:
        app = FastAPI()
        handle_exception(app)
        limiter = RateLimiter(times=2, seconds=10, ip_times=3)

        @app.get("/api/resource", dependencies=[Depends(limiter)])
        async def resource():
            return {"ok": True}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("10.0.0.1", 12345)),
            base_url="http://test",
        ) as client:
            ip_headers = {"X-Forwarded-For": "203.0.113.77"}
            assert (await client.get("/api/resource", headers={**ip_headers, "Authorization": f"Bearer {_issue_token('sess-1')}"})).status_code == 200
            assert (await client.get("/api/resource", headers={**ip_headers, "Authorization": f"Bearer {_issue_token('sess-2')}"})).status_code == 200
            assert (await client.get("/api/resource", headers={**ip_headers, "Authorization": f"Bearer {_issue_token('sess-3')}"})).status_code == 200
            # 4th distinct authenticated user from same IP hits ip_nat ceiling (3)
            blocked = await client.get("/api/resource", headers={**ip_headers, "Authorization": f"Bearer {_issue_token('sess-4')}"})
            assert blocked.status_code == 429
            assert int(blocked.headers["retry-after"]) >= 1
    finally:
        await close_rate_limiter()
