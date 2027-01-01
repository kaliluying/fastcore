"""供其他功能读取聊天结果、准备模型和授权查询日志的稳定入口。"""

from collections.abc import Awaitable, Callable
from typing import Any

from app.core.base_schema import AuthSchema
from app.core.dependencies import _check_token_online, _load_authenticated_user
from app.core.exceptions import CustomException
from app.plugin.module_ai.agent.public import hydrate_agent_runs_for_session
from app.plugin.module_ai.config import async_validate_model_base_url
from app.plugin.module_ai.shared.log_auth import authorize_runtime_log_access as _shared_authorize_runtime_log_access
from app.plugin.module_ai.shared.log_auth import query_runtime_logs as _shared_query_runtime_logs
from app.plugin.module_ai.shared.model_runtime import ToolChatModel
from app.plugin.module_ai.shared.model_runtime import prepare_tool_model as _shared_prepare_tool_model
from app.plugin.module_ai.shared.runtime_logs import RUNTIME_LOG_TOOL, RuntimeLogQuerySchema, redact_log_text
from app.plugin.module_ai.shared.runtime_logs import query_runtime_logs as _query_runtime_logs
from app.plugin.module_ai.shared.tracing import schedule_answer_feedback_sync
from app.plugin.module_ai.shared.usage import usage_context

from . import rag
from .crud import ChatSessionCRUD, run_identifier
from .model_config_service import load_runtime_chat_model_config

__all__ = [
    "RUNTIME_LOG_TOOL",
    "RuntimeLogQuerySchema",
    "ToolChatModel",
    "authorize_runtime_log_access",
    "get_saved_answer",
    "prepare_tool_model",
    "query_runtime_logs",
    "redact_log_text",
    "schedule_answer_feedback_sync",
    "usage_context",
]


async def prepare_tool_model(auth: AuthSchema) -> ToolChatModel:
    """加载并校验运行配置，复用现有模型客户端，不发起模型请求。"""
    return await _shared_prepare_tool_model(
        auth,
        config_loader=load_runtime_chat_model_config,
        url_validator=async_validate_model_base_url,
        model_getter=rag.get_cached_chat_model,
    )


async def authorize_runtime_log_access(
    auth: AuthSchema, *, token_checker: Callable[[Any, str], Awaitable[None]] | None = None
) -> None:
    """复查在线会话、凭据指纹和当前超管资格。"""
    await _shared_authorize_runtime_log_access(
        auth,
        token_checker=token_checker or _check_token_online,
        user_loader=_load_authenticated_user,
    )


async def query_runtime_logs(auth: AuthSchema, filters: RuntimeLogQuerySchema | dict) -> dict:
    """严格校验参数并在读取前后重新授权，撤权后的结果不得返回。"""
    return await _shared_query_runtime_logs(
        auth,
        filters,
        authorizer=authorize_runtime_log_access,
        reader=_query_runtime_logs,
    )


async def get_saved_answer(auth: AuthSchema, *, session_id: str, run_id: str) -> dict[str, Any]:
    session = await ChatSessionCRUD(auth).get_by_id_crud(session_id)
    if not session:
        raise CustomException(msg="会话不存在或无权访问", status_code=404)
    run = next((run for run in session.runs if isinstance(run, dict) and run_identifier(run) == run_id), None)
    if not run:
        raise CustomException(msg="回答未保存或已不在当前会话历史中", status_code=404)
    messages = run.get("messages", [])
    answer = next((message for message in messages if message.get("role") == "assistant"), None)
    question = next((message for message in messages if message.get("role") == "user"), {})
    if not answer:
        raise CustomException(msg="该记录没有可评价的回答", status_code=422)
    answer_text = answer.get("content", "")
    citations = answer.get("citations", [])
    langsmith_run_id = run.get("langsmith_run_id")
    agent_run_id = run.get("agent_run_id")
    contains_runtime_logs = bool(run.get("contains_runtime_logs"))
    if agent_run_id and (contains_runtime_logs or not answer_text):
        hydrated = await hydrate_agent_runs_for_session(auth, session_id, run_ids=[agent_run_id])
        agent_data = hydrated.get(agent_run_id)
        if agent_data is None:
            raise CustomException(msg="关联的诊断记录不存在或已失效", status_code=404)
        if agent_data.get("access_denied"):
            raise CustomException(
                msg=agent_data.get("access_denied_reason") or "无权访问该诊断记录",
                status_code=403,
            )
        contains_runtime_logs = contains_runtime_logs or bool(agent_data.get("use_runtime_logs"))
        answer_text = agent_data.get("result") or ""
        citations = agent_data.get("citations") or []
        langsmith_run_id = langsmith_run_id or agent_data.get("langsmith_run_id")
    return {
        "question": question.get("content", ""),
        "answer": answer_text,
        "citations": citations,
        "langsmith_run_id": langsmith_run_id,
        "contains_runtime_logs": contains_runtime_logs,
    }
