"""运行日志实时鉴权与受控查询入口，供 chat 与 agent 共同复用。"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

from app.api.v1.module_system.user.model import UserModel
from app.common.enums import RedisInitKeyConfig
from app.core.base_schema import AuthSchema
from app.core.dependencies import _check_token_online, _load_authenticated_user
from app.core.exceptions import CustomException
from app.core.security import verify_session_credentials

from .runtime_logs import RuntimeLogQuerySchema, redact_log_text
from .runtime_logs import query_runtime_logs as _query_runtime_logs


async def authorize_runtime_log_access(
    auth: AuthSchema,
    *,
    token_checker: Callable[[Any, str], Awaitable[None]] | None = None,
    user_loader: Callable[[int], Awaitable[Any]] | None = None,
) -> None:
    """复查在线会话、凭据指纹和当前超管资格。"""
    if getattr(getattr(auth, "user", None), "is_superuser", False) is not True:
        raise CustomException(msg="仅超级管理员可分析运行日志", status_code=403)
    session_id = auth.session_id
    if not auth.redis or not session_id:
        raise CustomException(msg="登录已失效，请重新登录后分析日志", status_code=401)
    await (token_checker or _check_token_online)(auth.redis, session_id)
    raw_session = await auth.redis.get(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}")
    if not raw_session:
        raise CustomException(msg="登录已失效，请重新登录后分析日志", status_code=401)
    try:
        session_info = json.loads(raw_session)
    except (TypeError, json.JSONDecodeError):
        raise CustomException(msg="登录已失效，请重新登录后分析日志", status_code=401) from None
    if not isinstance(session_info, dict):
        raise CustomException(msg="登录已失效，请重新登录后分析日志", status_code=401)
    if session_info.get("user_id") != auth.user.id:
        raise CustomException(msg="任务身份已失效", status_code=401)
    current_user = await (user_loader or _load_authenticated_user)(auth.user.id)
    verify_session_credentials(session_info, current_user.id, current_user.password)
    try:
        allowed = await auth.db.scalar(
            select(UserModel.id).where(
                UserModel.id == current_user.id,
                UserModel.is_superuser.is_(True),
                UserModel.is_deleted.is_(False),
                UserModel.status == 0,
            )
        )
    finally:
        await auth.db.rollback()
    if allowed is None:
        raise CustomException(msg="管理员权限已失效，请重新登录", status_code=403)


async def query_runtime_logs(
    auth: AuthSchema,
    filters: RuntimeLogQuerySchema | dict,
    *,
    authorizer: Callable[[AuthSchema], Awaitable[None]] | None = None,
    reader: Callable[[AuthSchema, RuntimeLogQuerySchema], Awaitable[dict]] | None = None,
) -> dict:
    """严格校验参数并在读取前后重新授权，撤权后的结果不得返回。"""
    try:
        query = RuntimeLogQuerySchema.model_validate(
            filters.model_dump() if isinstance(filters, RuntimeLogQuerySchema) else filters, strict=True
        )
    except ValidationError:
        raise CustomException(
            msg="日志工具参数不符合安全范围", status_code=422, data={"error_code": "invalid_tool_args"}
        ) from None
    query.keyword = redact_log_text(query.keyword)
    check = authorizer or authorize_runtime_log_access
    read = reader or _query_runtime_logs
    await check(auth)
    result = await read(auth, query)
    await check(auth)
    return result
