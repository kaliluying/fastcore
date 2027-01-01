import hashlib
import inspect
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from math import ceil
from typing import Any, Literal, NoReturn

from fastapi import Request, Response
from fastapi_limiter.depends import RateLimiter as _FastAPIRateLimiter
from pyrate_limiter import Duration, Rate, RateItem, RedisBucket
from redis.exceptions import NoScriptError

from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core.client_ip import get_client_ip
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.security import decode_access_token

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_DEFAULT_MEMORY_MAX_KEYS = 10_000
_LOG_THROTTLE_SECONDS = 30.0
_DEFAULT_AUTH_IP_MULTIPLIER = 5

FallbackPolicy = Literal["auto", "memory", "fail_open"]


class BoundedWindowLimiter:
    """线程/协程安全的有界固定窗口内存计数器（LRU + 过期淘汰，防内存泄漏）。"""

    def __init__(self, max_keys: int = _DEFAULT_MEMORY_MAX_KEYS) -> None:
        self.max_keys = max(1, int(max_keys))
        self._lock = threading.RLock()
        self._store: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def _evict_expired(self, now: float) -> None:
        expired_keys = [key for key, (_, expires_at) in self._store.items() if expires_at <= now]
        for key in expired_keys:
            self._store.pop(key, None)

    def hit(self, key: str, times: int, seconds: int) -> tuple[bool, int]:
        """消耗 1 次配额，返回 (是否放行, 建议等待毫秒数)。"""
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None or entry[1] <= now:
                if entry is None and len(self._store) >= self.max_keys:
                    self._evict_expired(now)
                    while len(self._store) >= self.max_keys:
                        self._store.popitem(last=False)
                count = 1
                expires_at = now + seconds
                self._store[key] = (count, expires_at)
                self._store.move_to_end(key)
                if count > times:
                    return False, max(1, ceil((expires_at - now) * 1000))
                return True, 0

            count, expires_at = entry
            self._store.move_to_end(key)
            if count >= times:
                return False, max(1, ceil((expires_at - now) * 1000))
            self._store[key] = (count + 1, expires_at)
            return True, 0

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


_memory_limiter = BoundedWindowLimiter(max_keys=_DEFAULT_MEMORY_MAX_KEYS)
_redis_client: Any | None = None
_redis_prefix: str = settings.REQUEST_LIMITER_REDIS_PREFIX
_redis_script_hash: str | None = None
_last_warn_at: dict[str, float] = {}
_warn_lock = threading.Lock()


def memory_fallback_hit(key: str, times: int, seconds: int) -> tuple[bool, int]:
    """共享的进程内有界兜底计数器，供 HTTP 写请求与登录限流复用。"""
    return _memory_limiter.hit(key, times, seconds)


def reset_memory_fallback() -> None:
    """清空进程内兜底计数器（主要用于测试隔离）。"""
    _memory_limiter.clear()


def _warn_throttled(category: str, message: str, exc: BaseException) -> None:
    now = time.monotonic()
    with _warn_lock:
        last = _last_warn_at.get(category, 0.0)
        if now - last < _LOG_THROTTLE_SECONDS:
            return
        _last_warn_at[category] = now
    logger.warning("{}: {}: {}", message, type(exc).__name__, exc)


def _extract_verified_user_id(request: Request) -> int | str | None:
    """仅从已完成认证的 request.state.ctx 读取 user_id，不信任未校验的 JWT。"""
    state = getattr(request, "state", None)
    if state is None:
        return None
    ctx = getattr(state, "ctx", None)
    if ctx is not None:
        user_id = getattr(ctx, "user_id", None)
        if user_id is not None and user_id != "":
            return user_id
    return None


def _extract_bearer_token(authorization: str) -> str | None:
    value = authorization.strip()
    if value.lower().startswith("bearer "):
        token = value[7:].strip()
        return token or None
    return None


async def _resolve_verified_user_id(request: Request) -> int | str | None:
    """解析经服务端验签且在线会话确认的 user_id；失败或伪造时一律返回 None。

    兼容全局 router 级 ``Depends(RateLimiter(...))`` 早于 endpoint 级 ``get_current_user``
    执行的顺序：优先读取 ``request.state.ctx.user_id``；缺失时复用已验签的
    ``ctx.jwt_payload`` 或对 ``Authorization: Bearer`` 执行 ``decode_access_token``，
    拒绝 refresh/过期/签名非法令牌，再从 Redis ``USER_SESSION:{session_id}`` 查询真实 ``user_id``。
    """
    existing = _extract_verified_user_id(request)
    if existing is not None:
        return existing

    session_id: str | None = None
    state = getattr(request, "state", None)
    ctx = getattr(state, "ctx", None) if state is not None else None
    if ctx is not None:
        payload = getattr(ctx, "jwt_payload", None)
        if payload is not None and not getattr(payload, "is_refresh", True):
            sid = getattr(ctx, "session_id", None) or getattr(payload, "sub", None)
            if isinstance(sid, str) and sid:
                session_id = sid

    if session_id is None:
        token = _extract_bearer_token(request.headers.get("Authorization", ""))
        if not token:
            return None
        try:
            payload = decode_access_token(token)
        except Exception:
            # 严禁记录明文令牌或接受未验签 payload，回退到未认证 IP 维度限流。
            return None
        if payload is None or getattr(payload, "is_refresh", True):
            return None
        sid = getattr(payload, "sub", None)
        if isinstance(sid, str) and sid:
            session_id = sid

    if not session_id or _redis_client is None or not hasattr(_redis_client, "get"):
        return None

    try:
        raw = await _await_if_needed(_redis_client.get(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"))
    except Exception:
        return None
    if not raw:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    try:
        session_info = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(session_info, dict):
        return None
    user_id = session_info.get("user_id")
    if isinstance(user_id, int) and not isinstance(user_id, bool) and user_id > 0:
        return user_id
    return None


def _resolve_route_template(request: Request) -> str:
    """优先取路由模板 path（如 /items/{item_id}），避免高基数路径导致 Redis key 爆炸。"""
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path:
        return route_path
    return str(request.scope.get("path") or "")


async def rate_limit_identifier(request: Request) -> str:
    """生成限流标识：已认证按 user:{id}，否则按可信客户端 ip:{ip}，路径优先用路由模板。"""
    path = _resolve_route_template(request)
    user_id = _extract_verified_user_id(request)
    if user_id is not None:
        return f"user:{user_id}:{path}"
    return f"ip:{get_client_ip(request)}:{path}"


def http_limit_callback(request: Request, response: Response, expire: int | None = None) -> NoReturn:
    """HTTP 触发限流时的默认回调：抛出 429 并透传标准 Retry-After 响应头。

    Args:
        request (Request): 当前请求。
        response (Response): 当前响应（保留与 fastapi-limiter 0.2.x 回调签名一致）。
        expire (int | None): 剩余冷却毫秒数；缺省时回退到全局窗口秒数。

    Raises:
        CustomException: 请求触发限流，返回 429 状态和剩余冷却时间。
    """
    if expire is None:
        expires = max(1, int(settings.RATE_LIMITER_SECONDS))
    else:
        expires = max(1, ceil(expire / 1000))
    retry_after = str(expires)
    raise CustomException(
        status_code=429,
        msg="请求过于频繁，请稍后重试！",
        data={"Retry-After": retry_after},
        headers={"Retry-After": retry_after},
    )


async def _await_if_needed(value: Any) -> Any:
    """pyrate-limiter 异步 Redis 客户端返回同步/异步联合类型，统一等待可等待对象。"""
    if inspect.isawaitable(value):
        return await value
    return value


async def init_rate_limiter(redis_client: Any, prefix: str | None = None) -> None:
    """初始化基于 fastapi-limiter 0.2.x + pyrate-limiter RedisBucket 的限流器。"""
    global _redis_client, _redis_prefix, _redis_script_hash

    resolved_prefix = prefix if prefix is not None else settings.REQUEST_LIMITER_REDIS_PREFIX
    probe_bucket: RedisBucket = await _await_if_needed(
        RedisBucket.init(
            rates=[Rate(1, Duration.SECOND)],
            redis=redis_client,
            bucket_key=f"{resolved_prefix}__init__",
        )
    )
    _redis_client = redis_client
    _redis_prefix = resolved_prefix
    _redis_script_hash = probe_bucket.script_hash


async def close_rate_limiter() -> None:
    """清理限流器运行期引用（Redis 连接本身由全局事件关闭）。"""
    global _redis_client, _redis_script_hash
    _redis_client = None
    _redis_script_hash = None


def get_redis_client() -> Any | None:
    """返回已初始化的限流器 Redis 客户端（未初始化时为 None）。"""
    return _redis_client


def _build_redis_bucket_key(times: int, seconds: int, identifier: str) -> str:
    digest = hashlib.sha256(f"{times}:{seconds}:{identifier}".encode()).hexdigest()
    return f"{_redis_prefix}{digest}"


def _should_use_memory_fallback(method: str, fallback: FallbackPolicy) -> bool:
    if fallback == "memory":
        return True
    if fallback == "fail_open":
        return False
    return method.upper() not in _READ_METHODS


async def _invoke_callback(
    callback: Callable[..., Any],
    request: Request,
    response: Response,
    retry_after_ms: int,
) -> Any:
    """兼容 2 参数（fastapi-limiter 0.2.x）与 3 参数（携带剩余毫秒数）的回调签名。"""
    params = inspect.signature(callback).parameters
    if len(params) >= 3 or any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params.values()):
        result = callback(request, response, retry_after_ms)
    else:
        result = callback(request, response)
    if inspect.isawaitable(result):
        return await result
    return result


class RateLimiter(_FastAPIRateLimiter):
    """适配 fastapi-limiter 0.2.x 的薄封装多维组合限流依赖。

    默认标识器（``rate_limit_identifier``）下：
    - 已认证请求（经 JWT 验签 + 在线会话确认的 ``user_id``）：先校验用户桶
      ``user:{user_id}:{route_path}``（上限 ``times``），再校验认证 NAT IP 顶棚桶
      ``ip_nat:{ip}:{route_path}``（上限 ``ip_times``，默认为 ``times * 5``），
      既避免同出口 NAT 多用户互相挤占，又约束单账号跨 IP 滥用与单 IP 洪水；
    - 未认证或令牌无效/伪造请求：回退到 ``ip:{ip}:{route_path}``（上限 ``times``）；
    - Redis 故障时：读请求（GET/HEAD/OPTIONS）fail-open，写请求或显式 memory 策略走有界内存兜底。
    """

    def __init__(
        self,
        times: int,
        seconds: int,
        *,
        identifier: Callable[..., Any] = rate_limit_identifier,
        callback: Callable[..., Any] = http_limit_callback,
        fallback: FallbackPolicy = "auto",
        ip_multiplier: int = _DEFAULT_AUTH_IP_MULTIPLIER,
        ip_times: int | None = None,
    ) -> None:
        if times <= 0 or seconds <= 0:
            raise ValueError("RATE_LIMITER_TIMES 和 RATE_LIMITER_SECONDS 必须为正整数")
        self.times = int(times)
        self.seconds = int(seconds)
        self.milliseconds = self.seconds * 1000
        self.fallback: FallbackPolicy = fallback
        self.identifier = identifier
        self.callback = callback
        self.blocking = False
        self.limiter = None  # type: ignore[assignment]
        self._rates = [Rate(self.times, Duration.SECOND * self.seconds)]
        resolved_ip_times = (
            max(self.times, int(ip_times))
            if ip_times is not None
            else self.times * max(1, int(ip_multiplier))
        )
        self._auth_ip_times = resolved_ip_times
        self._auth_ip_rates = [Rate(self._auth_ip_times, Duration.SECOND * self.seconds)]

    async def _acquire_redis(
        self,
        bucket_key: str,
        item_name: str,
        *,
        rates: list[Rate] | None = None,
    ) -> tuple[bool, int]:
        global _redis_script_hash
        if _redis_client is None or _redis_script_hash is None:
            raise RuntimeError("请求限流器尚未初始化")

        active_rates = rates if rates is not None else self._rates
        bucket = RedisBucket(
            rates=active_rates,
            redis=_redis_client,
            bucket_key=bucket_key,
            script_hash=_redis_script_hash,
        )
        item = RateItem(name=item_name, timestamp=bucket.now(), weight=1)
        try:
            allowed = bool(await _await_if_needed(bucket.put(item)))
        except NoScriptError:
            probe: RedisBucket = await _await_if_needed(
                RedisBucket.init(
                    rates=active_rates,
                    redis=_redis_client,
                    bucket_key=f"{_redis_prefix}__init__",
                )
            )
            _redis_script_hash = probe.script_hash
            bucket = RedisBucket(
                rates=active_rates,
                redis=_redis_client,
                bucket_key=bucket_key,
                script_hash=_redis_script_hash,
            )
            allowed = bool(await _await_if_needed(bucket.put(item)))

        if allowed:
            try:
                await _await_if_needed(bucket.leak(item.timestamp))
            except NoScriptError as exc:
                _warn_throttled("redis_leak_noscript", "限流桶过期成员清理脚本缺失", exc)
            except Exception as exc:
                _warn_throttled("redis_leak", "限流桶过期成员清理失败", exc)
            try:
                await _redis_client.expire(bucket_key, self.seconds + 5)
            except Exception as exc:
                _warn_throttled("redis_expire", "限流键 TTL 设置失败", exc)
            return True, 0

        try:
            wait_ms = await _await_if_needed(bucket.waiting(item))
        except Exception:
            wait_ms = self.milliseconds
        if not isinstance(wait_ms, int) or wait_ms <= 0:
            wait_ms = self.milliseconds
        return False, max(1, wait_ms)

    async def _check_dimension(
        self,
        request: Request,
        response: Response,
        *,
        raw_id: str,
        limit: int,
        rates: list[Rate],
    ) -> None:
        bucket_key = _build_redis_bucket_key(limit, self.seconds, raw_id)
        try:
            allowed, retry_after_ms = await self._acquire_redis(bucket_key, raw_id, rates=rates)
        except CustomException:
            raise
        except Exception as exc:
            method = (request.method or "").upper()
            if _should_use_memory_fallback(method, self.fallback):
                _warn_throttled("redis_memory_fallback", "Redis 限流异常，写请求切换进程内兜底限流", exc)
                allowed, retry_after_ms = memory_fallback_hit(
                    f"{limit}:{self.seconds}:{raw_id}",
                    limit,
                    self.seconds,
                )
            else:
                _warn_throttled("redis_fail_open", "Redis 限流异常，读请求已 fail-open 放行", exc)
                return

        if not allowed:
            await _invoke_callback(self.callback, request, response, max(1, retry_after_ms))

    async def __call__(self, request: Request, response: Response) -> None:
        if self.identifier is not rate_limit_identifier:
            raw_id = await self.identifier(request)
            await self._check_dimension(request, response, raw_id=raw_id, limit=self.times, rates=self._rates)
            return

        path = _resolve_route_template(request)
        user_id = await _resolve_verified_user_id(request)
        if user_id is None:
            await self._check_dimension(
                request,
                response,
                raw_id=f"ip:{get_client_ip(request)}:{path}",
                limit=self.times,
                rates=self._rates,
            )
            return

        await self._check_dimension(
            request,
            response,
            raw_id=f"user:{user_id}:{path}",
            limit=self.times,
            rates=self._rates,
        )
        await self._check_dimension(
            request,
            response,
            raw_id=f"ip_nat:{get_client_ip(request)}:{path}",
            limit=self._auth_ip_times,
            rates=self._auth_ip_rates,
        )
