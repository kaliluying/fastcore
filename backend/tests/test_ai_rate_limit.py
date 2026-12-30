import asyncio
from contextlib import aclosing
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.exceptions import CustomException
from app.core.http_limit import reset_memory_fallback
from app.plugin.module_ai.agent import runtime
from app.plugin.module_ai.chat import stream as chat_stream
from app.plugin.module_ai.chat import usage
from app.plugin.module_ai.chat.model_config_service import ChatModelRuntimeConfig
from app.plugin.module_ai.chat.usage_model import AiUsageRecordModel
from app.plugin.module_ai.config import AiPluginSettings

pytest_plugins = ("ai_usage_fixtures",)

CONFIG = ChatModelRuntimeConfig("openai", "https://fixture.invalid/v1", "fixture", "synthetic-key")


@pytest.fixture(autouse=True)
def _clean_limit_state():
    reset_memory_fallback()
    runtime.reset_agent_concurrency()
    yield
    reset_memory_fallback()
    runtime.reset_agent_concurrency()


def test_ai_limit_settings_defaults_and_non_negative_validation():
    defaults = AiPluginSettings()
    assert defaults.AI_QPS_LIMIT_PER_MIN == 10
    assert defaults.AI_MAX_CONCURRENT_GLOBAL == 8
    assert defaults.AI_MAX_CONCURRENT_PER_USER == 2

    disabled = AiPluginSettings(
        AI_QPS_LIMIT_PER_MIN=0,
        AI_MAX_CONCURRENT_GLOBAL=0,
        AI_MAX_CONCURRENT_PER_USER=0,
    )
    assert disabled.AI_QPS_LIMIT_PER_MIN == 0
    assert disabled.AI_MAX_CONCURRENT_GLOBAL == 0
    assert disabled.AI_MAX_CONCURRENT_PER_USER == 0

    for field in ("AI_QPS_LIMIT_PER_MIN", "AI_MAX_CONCURRENT_GLOBAL", "AI_MAX_CONCURRENT_PER_USER"):
        with pytest.raises(ValidationError):
            AiPluginSettings(**{field: -1})


async def test_qps_limit_rejects_11th_call_without_deducting_daily_quota(usage_storage, monkeypatch):
    monkeypatch.setattr(usage.ai_settings, "AI_QPS_LIMIT_PER_MIN", 10)
    monkeypatch.setattr(usage, "_get_qps_redis", lambda: None)
    await usage.set_quota(1, 50)

    for _ in range(10):
        await usage.reserve_call(CONFIG, "chat")

    with pytest.raises(CustomException) as exc_info:
        await usage.reserve_call(CONFIG, "chat")

    exc = exc_info.value
    assert exc.status_code == 429
    assert exc.data["error_code"] == "ai_rate_limited"
    assert exc.headers is not None and int(exc.headers["Retry-After"]) >= 1
    assert exc.data["Retry-After"] == exc.headers["Retry-After"]

    summary = await usage.usage_summary(1, usage.usage_day())
    assert summary["calls"] == 10
    assert summary["remaining"] == 40
    async with usage_storage() as db:
        count = await db.scalar(select(func.count()).select_from(AiUsageRecordModel))
    assert count == 10

    # Other users have an independent QPS bucket.
    with usage.usage_context(2):
        await usage.reserve_call(CONFIG, "chat")


async def test_qps_lua_atomic_script_and_ttl_minus_one_self_heal(monkeypatch):
    calls: list[tuple] = []

    class LuaRedis:
        async def eval(self, script, numkeys, key, seconds):
            calls.append(("eval", script, numkeys, key, seconds))
            return [1, int(seconds)]

    monkeypatch.setattr(usage.ai_settings, "AI_QPS_LIMIT_PER_MIN", 10)
    monkeypatch.setattr(usage, "_get_qps_redis", lambda: LuaRedis())
    await usage.enforce_ai_qps_limit(42)
    assert len(calls) == 1
    assert calls[0][0] == "eval"
    assert calls[0][2] == 1
    assert calls[0][3].startswith("ai:qps:")
    assert calls[0][4] == "60"

    # Simulate a Redis double without Lua eval and a leaked key with ttl == -1.
    no_eval_calls: list[tuple] = []

    class NoEvalRedis:
        async def eval(self, *args):
            raise NotImplementedError("eval unsupported")

        async def incr(self, key):
            no_eval_calls.append(("incr", key))
            return 5

        async def ttl(self, key):
            no_eval_calls.append(("ttl", key))
            return -1

        async def expire(self, key, seconds):
            no_eval_calls.append(("expire", key, seconds))
            return True

    count, ttl = await usage._incr_ai_qps_counter(NoEvalRedis(), "ai:qps:test", 60)
    assert count == 5 and ttl == 60
    assert ("expire", "ai:qps:test", 60) in no_eval_calls


async def test_qps_redis_error_falls_back_to_bounded_memory_limiter(usage_storage, monkeypatch):
    class BrokenRedis:
        async def eval(self, *args):
            raise ConnectionError("redis down")

    monkeypatch.setattr(usage.ai_settings, "AI_QPS_LIMIT_PER_MIN", 2)
    monkeypatch.setattr(usage, "_get_qps_redis", lambda: BrokenRedis())

    await usage.enforce_ai_qps_limit(7)
    await usage.enforce_ai_qps_limit(7)
    with pytest.raises(CustomException) as exc_info:
        await usage.enforce_ai_qps_limit(7)
    assert exc_info.value.status_code == 429
    assert exc_info.value.data["error_code"] == "ai_rate_limited"


async def test_qps_limit_zero_disables_check(monkeypatch):
    monkeypatch.setattr(usage.ai_settings, "AI_QPS_LIMIT_PER_MIN", 0)
    monkeypatch.setattr(usage, "_get_qps_redis", lambda: (_ for _ in ()).throw(AssertionError("should not touch redis")))
    for _ in range(25):
        await usage.enforce_ai_qps_limit(99)


async def test_agent_concurrency_per_user_global_cancel_cleanup_and_disable(monkeypatch):
    gate = asyncio.Event()
    started_count = 0

    async def fake_process_run(run, redis, *, on_event=None, allow_write_tools=True):
        nonlocal started_count
        started_count += 1
        if on_event is not None:
            await on_event({"type": "started", "run_id": run.run_id})
        await gate.wait()

    monkeypatch.setattr(runtime, "process_run", fake_process_run)
    monkeypatch.setattr(runtime.ai_settings, "AI_MAX_CONCURRENT_GLOBAL", 3)
    monkeypatch.setattr(runtime.ai_settings, "AI_MAX_CONCURRENT_PER_USER", 2)

    def make_run(user_id: int, run_id: str):
        return SimpleNamespace(user_id=user_id, run_id=run_id)

    s1 = runtime.run_agent_stream(make_run(1, "run-11111111"), None)
    s2 = runtime.run_agent_stream(make_run(1, "run-22222222"), None)
    assert (await anext(s1))["type"] == "started"
    assert (await anext(s2))["type"] == "started"
    assert runtime.get_agent_concurrency_stats() == {"active_global": 2, "active_by_user": {1: 2}}

    # 3rd concurrent run for same user rejected by per-user limit.
    s3 = runtime.run_agent_stream(make_run(1, "run-33333333"), None)
    with pytest.raises(CustomException) as user_exc:
        await anext(s3)
    assert user_exc.value.status_code == 429
    assert user_exc.value.data["error_code"] == "agent_user_concurrency_limited"
    assert user_exc.value.headers is not None and user_exc.value.headers["Retry-After"] == "5"

    # Different user occupies the 3rd global slot.
    s4 = runtime.run_agent_stream(make_run(2, "run-44444444"), None)
    assert (await anext(s4))["type"] == "started"
    assert runtime.get_agent_concurrency_stats() == {"active_global": 3, "active_by_user": {1: 2, 2: 1}}

    # 4th concurrent run rejected by global limit.
    s5 = runtime.run_agent_stream(make_run(3, "run-55555555"), None)
    with pytest.raises(CustomException) as global_exc:
        await anext(s5)
    assert global_exc.value.status_code == 429
    assert global_exc.value.data["error_code"] == "agent_concurrency_limited"
    assert global_exc.value.headers is not None and global_exc.value.headers["Retry-After"] == "5"

    # Early close / disconnect strictly releases slots and drops zeroed user keys.
    await s1.aclose()
    assert runtime.get_agent_concurrency_stats() == {"active_global": 2, "active_by_user": {1: 1, 2: 1}}
    await s2.aclose()
    assert runtime.get_agent_concurrency_stats() == {"active_global": 1, "active_by_user": {2: 1}}
    await s4.aclose()
    assert runtime.get_agent_concurrency_stats() == {"active_global": 0, "active_by_user": {}}

    # Setting limits to 0 disables concurrency checks.
    monkeypatch.setattr(runtime.ai_settings, "AI_MAX_CONCURRENT_GLOBAL", 0)
    monkeypatch.setattr(runtime.ai_settings, "AI_MAX_CONCURRENT_PER_USER", 0)
    streams = [runtime.run_agent_stream(make_run(1, f"run-u{i}000000"), None) for i in range(4)]
    for s in streams:
        assert (await anext(s))["type"] == "started"
    assert runtime.get_agent_concurrency_stats() == {"active_global": 4, "active_by_user": {1: 4}}
    for s in streams:
        await s.aclose()
    assert runtime.get_agent_concurrency_stats() == {"active_global": 0, "active_by_user": {}}
    assert started_count == 7


async def test_chat_events_sse_surfaces_rate_limit_error_code_and_retry_after(monkeypatch):
    class FakeService:
        def __init__(self, auth):
            pass

        async def chat_query(self, query, *, structured=True):
            raise CustomException(
                msg="您当前并发进行的 AI 任务过多，请等待完成后重试",
                status_code=429,
                data={"error_code": "agent_user_concurrency_limited", "Retry-After": "5", "retry_after": 5},
                headers={"Retry-After": "5"},
            )
            yield {}  # pragma: no cover

    class DummyDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(chat_stream, "async_db_session", lambda: DummyDb())
    monkeypatch.setattr(chat_stream, "ChatService", FakeService)

    auth = SimpleNamespace(model_copy=lambda update: SimpleNamespace(**update))
    query = SimpleNamespace(request_id="req-limit-1")
    frames = []
    async with aclosing(chat_stream.chat_events(auth, query)) as gen:
        async for frame in gen:
            frames.append(frame)

    assert len(frames) == 1
    body = frames[0].decode("utf-8") if isinstance(frames[0], bytes) else str(frames[0])
    assert "agent_user_concurrency_limited" in body
    assert '"Retry-After": "5"' in body
    assert '"retry_after": 5' in body
