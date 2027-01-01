import time
import uuid
from dataclasses import replace

from starlette.datastructures import MutableHeaders
from starlette.middleware.base import RequestResponseEndpoint
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.common.response import ErrorResponse
from app.config.setting import settings
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.request_context import RequestContext, reset_correlation_id, set_correlation_id
from app.core.security import decode_access_token


def _strip_bearer(authorization: str) -> str | None:
    """从 Authorization header 提取 token，非 Bearer 返回 None。"""
    v = authorization.strip()
    if v.lower().startswith("bearer "):
        v = v[7:].strip()
    elif v.lower().startswith("bearer"):
        v = v[6:].strip()
    else:
        return None
    return v or None


def _get_scope_header(scope: Scope, header_name: bytes) -> str:
    """从 ASGI scope.headers 读取首个匹配请求头（ASCII/Latin-1 解码）。"""
    for key, value in scope.get("headers", ()):
        if key.lower() == header_name:
            return value.decode("latin-1")
    return ""


class CustomCORSMiddleware(CORSMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(
            app,
            allow_origins=settings.ALLOW_ORIGINS,
            allow_methods=settings.ALLOW_METHODS,
            allow_headers=settings.ALLOW_HEADERS,
            allow_credentials=settings.ALLOW_CREDENTIALS,
            expose_headers=settings.CORS_EXPOSE_HEADERS,
        )


class RequestLogMiddleware:
    """纯 ASGI 请求日志与会话上下文注入中间件（消除 BaseHTTPMiddleware 任务组开销）。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _hydrate_session_id_from_auth(state: dict, authorization: str) -> None:
        """从 state['ctx'] 或 JWT 中提取 session_id 并写入 ctx（纯 side-effect）。"""
        ctx = state.get("ctx")
        if ctx:
            if ctx.session_id:
                return
            if ctx.jwt_user_info:
                sid = ctx.jwt_user_info.get("session_id")
                if sid:
                    state["ctx"] = replace(ctx, session_id=sid)
                    return

        token = _strip_bearer(authorization)
        if not token:
            return
        try:
            payload = decode_access_token(token)
            if not payload or not hasattr(payload, "sub"):
                return
            sid = payload.sub
            if sid:
                base = ctx or RequestContext()
                state["ctx"] = replace(
                    base,
                    jwt_payload=payload,
                    session_id=sid,
                    jwt_token=token,
                )
        except Exception as exc:
            # 未登录或 token 无效时不影响请求主流程，但保留排查线索
            logger.debug("解析请求上下文 session_id 失败: {}", exc)

    @staticmethod
    def _hydrate_session_id(request: Request) -> None:
        """从 request.state.ctx 或 JWT 中提取 session_id 并写入 ctx（兼容单测直接调用）。"""
        state = request.scope.setdefault("state", {})
        RequestLogMiddleware._hydrate_session_id_from_auth(state, request.headers.get("Authorization", ""))

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """兼容保留的 dispatch 入口（供单测直接调用）。"""
        start_time = time.perf_counter()
        self._hydrate_session_id(request)

        logger.info(
            "请求: {} {} | client={}",
            request.method,
            request.url.path,
            request.client.host if request.client else "unknown",
        )

        try:
            response = await call_next(request)
            process_time = round(time.perf_counter() - start_time, 5)
            response.headers["X-Process-Time"] = str(process_time)
            logger.info("响应: {} | {:.1f}ms", response.status_code, process_time * 1000)
            return response
        except CustomException as e:
            logger.exception("中间件异常: {}", e)
            return ErrorResponse(msg=e.msg, code=e.code, status_code=e.status_code, headers=e.headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.perf_counter()
        state = scope.setdefault("state", {})
        self._hydrate_session_id_from_auth(state, _get_scope_header(scope, b"authorization"))

        method = scope.get("method", "")
        path = scope.get("path", "")
        client = scope.get("client")
        client_host = client[0] if client else "unknown"
        logger.info("请求: {} {} | client={}", method, path, client_host)

        response_started = False
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                process_time = round(time.perf_counter() - start_time, 5)
                MutableHeaders(scope=message)["X-Process-Time"] = str(process_time)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
            process_time = round(time.perf_counter() - start_time, 5)
            logger.info("响应: {} | {:.1f}ms", status_code, process_time * 1000)
        except CustomException as e:
            logger.exception("中间件异常: {}", e)
            if response_started:
                raise
            response = ErrorResponse(msg=e.msg, code=e.code, status_code=e.status_code, headers=e.headers)
            await response(scope, receive, send)


class CustomGZipMiddleware(GZipMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app, minimum_size=settings.GZIP_MIN_SIZE, compresslevel=settings.GZIP_COMPRESS_LEVEL)


class SecurityHeadersMiddleware:
    """纯 ASGI 安全响应头中间件。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        headers: list[tuple[str, str]] = []
        if settings.HSTS_ENABLE:
            headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains; preload"))
        headers.extend(
            [
                ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "strict-origin-when-cross-origin"),
                (
                    "Permissions-Policy",
                    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), magnetometer=(), gyroscope=()",
                ),
            ]
        )
        self._headers = tuple(headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in self._headers:
                    headers[key] = value
            await send(message)

        await self.app(scope, receive, send_wrapper)


class CorrelationIdMiddleware:
    """纯 ASGI 请求关联 ID 中间件。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._header = "X-Correlation-ID"
        self._header_lower = b"x-correlation-id"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        cid = _get_scope_header(scope, self._header_lower) or str(uuid.uuid4())
        token = set_correlation_id(cid)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[self._header] = cid
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            reset_correlation_id(token)
