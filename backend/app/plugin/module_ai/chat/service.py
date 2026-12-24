from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from copy import deepcopy
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.core.base_schema import AuthSchema, PageResultSchema
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.config import async_validate_model_base_url
from app.plugin.module_ai.knowledge.public import accessible_knowledge_base_ids
from app.plugin.module_ai.memory.public import MemoryService
from app.plugin.module_ai.shared.runtime_logs import redact_log_text

from . import rag
from .crud import ChatSession, ChatSessionCRUD, run_identifier
from .log_context import log_query_contexts
from .memory_worker import wake_memory_worker
from .model import ChatSessionModel
from .model_config_service import (
    get_active_chat_model_config,
    load_runtime_chat_model_config,
)
from .model_config_service import (
    get_model_config as get_runtime_model_config,
)
from .model_config_service import list_provider_models as list_runtime_provider_models
from .model_config_service import (
    update_embedding_model_config as update_runtime_embedding_model_config,
)
from .model_config_service import (
    update_model_config as update_runtime_model_config,
)
from .rag import KeywordKnowledgeRetriever
from .schema import (
    AiEmbeddingModelConfigUpdateSchema,
    AiModelConfigOutSchema,
    AiModelConfigUpdateSchema,
    AiModelListRequestSchema,
    ChatQuerySchema,
    ChatSessionCreateSchema,
    ChatSessionQueryParam,
    ChatSessionUpdateSchema,
)

MAX_CHAT_LOG_ENTRIES = 100
MAX_CHAT_LOG_ENTRY_CHARS = 64_000
MAX_CHAT_LOG_TOTAL_CHARS = 120_000

# 自动启用运行日志工具（仅超管）的意图识别规则：
# - 中文故障/日志关键词；
# - 英文词使用 ASCII 字母数字边界，既支持中英混排，又避免 catalog/login/blog/dialog/acid/log2 误命中；
# - 常见异常类名按大驼峰匹配；
# - HTTP 4xx/5xx 状态码排除前后数字/小数点及常见中文数量词单位（如“500 字”、“端口 5000”）。
_RUNTIME_LOG_ZH_INTENT = re.compile(
    r"日志|报错|异常|故障|崩溃|堆栈|调用栈|栈信息|超时|排查|告警|卡死|无响应|死锁|内存溢出|熔断|限流|状态码|链路追踪|"
    r"(?:系统|服务|后端|接口|请求|运行|网络|连接|数据库|内部|网关|返回|出现|发生|分析|查[看询]?|最近|刚才|线上)错误|"
    r"错误(?:信息|码|率|原因|详情)|"
    r"(?:接口|请求|调用|连接|启动|执行|服务|系统|后端|登录|认证|鉴权|任务|查询|上传|保存|处理)失败|"
    r"(?:服务|后端|系统|接口|进程|节点)挂了|拒绝连接|连不上|请求\s*id(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RUNTIME_LOG_EN_INTENT = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"logs?|errors?|exceptions?|tracebacks?|stack[\s_-]?traces?|"
    r"timeouts?|timed[\s_-]?out|crash(?:ed|es|ing)?|failed|failures?|"
    r"warnings?|warn|critical|fatal|panic|stderr|oom|"
    r"cid|request[\s_-]?id|trace[\s_-]?id|correlation[\s_-]?id|x-request-id|"
    r"[45]xx|http[\s_-]?[45]\d{2}"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RUNTIME_LOG_TYPE_NAME_INTENT = re.compile(
    r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9]*(?:Error|Exception)(?![A-Za-z0-9])"
)
_RUNTIME_LOG_STATUS_CODE_INTENT = re.compile(
    r"(?:(?:状态码|http|status|code)[\s:：=]*[45]\d{2}(?![A-Za-z0-9.])|"
    r"(?<![A-Za-z0-9.])(?:401|403|404|408|422|429|500|502|503|504)"
    r"(?![A-Za-z0-9.]|\s*[元块个字条万千百秒分时天米斤克倍%％]))",
    re.IGNORECASE,
)

_APPROVAL_EVENT_STATUS: dict[str, str] = {
    "approval_approved": "approved",
    "approval_rejected": "rejected",
    "approval_executed": "executed",
}


def has_runtime_log_intent(message: str) -> bool:
    """判断纯文本提问是否包含运行日志或故障排查意图。"""
    text = (message or "").strip()
    if not text:
        return False
    return bool(
        _RUNTIME_LOG_ZH_INTENT.search(text)
        or _RUNTIME_LOG_EN_INTENT.search(text)
        or _RUNTIME_LOG_TYPE_NAME_INTENT.search(text)
        or _RUNTIME_LOG_STATUS_CODE_INTENT.search(text)
    )


def should_trigger_log_routing(
    *,
    is_superuser: bool,
    has_session_id: bool,
    message: str,
    explicit_log: bool = False,
    has_knowledge_bases: bool = False,
    has_files: bool = False,
) -> bool:
    """决定当前对话是否默认启用 query_runtime_logs 工具。

    规则：
    1. 显式传入 use_runtime_logs / log_query / log_context_id 时始终启用，由下游统一校验权限；
    2. 非超管或无登录 session_id 时不启用；
    3. 携带临时附件且未显式请求日志时跳过自动日志绑定（避免把日志附件误当线上日志）；
    4. 其余超管提问（包括同时选择知识库的联合排查场景）按故障/日志意图启用。
    """
    if explicit_log:
        return True
    if not is_superuser or not has_session_id:
        return False
    if has_files:
        return False
    return has_runtime_log_intent(message)


def _build_attachment_citations(files: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for index, file in enumerate(files or [], 1):
        if not isinstance(file, dict):
            continue
        raw = file.get("content") or file.get("text") or file.get("summary")
        if not isinstance(raw, str) or not raw.strip():
            continue
        name = str(file.get("name") or file.get("filename") or f"file-{index}")
        citations.append(
            {
                "id": str(index),
                "title": name,
                "snippet": rag._clip(raw.strip(), rag.MAX_DOCUMENT_CHARS),
            }
        )
    return citations


def _has_pending_approval_in_hydrated_run(agent_data: dict[str, Any] | None) -> bool:
    if not isinstance(agent_data, dict):
        return False
    if agent_data.get("access_denied") or agent_data.get("status") != "awaiting_approval":
        return False
    approvals = agent_data.get("approvals")
    if isinstance(approvals, list) and approvals:
        return any(isinstance(item, dict) and item.get("status") == "pending" for item in approvals)
    return True


async def _format_session_data(session: ChatSession, auth: AuthSchema | None = None) -> dict[str, Any]:
    session_dict = session.to_dict()
    session_data = session_dict.get("session_data") or {}
    runs = session_dict.get("runs") or []
    has_pending_approval = False
    if auth:
        runs = deepcopy(runs)
        agent_run_ids = [
            str(run["agent_run_id"])
            for run in runs
            if isinstance(run, dict) and isinstance(run.get("agent_run_id"), str) and run["agent_run_id"]
        ]
        hydrated_runs: dict[str, dict[str, Any]] = {}
        if agent_run_ids and getattr(auth, "db", None) is not None and getattr(auth, "user", None) is not None:
            hydrated_runs = await agent_public.hydrate_agent_runs_for_session(
                auth,
                session.session_id,
                run_ids=agent_run_ids,
            )

        citation_access: dict[tuple[int, ...], bool] = {}
        for run in runs:
            if not isinstance(run, dict):
                continue
            run["run_id"] = run_identifier(run)
            agent_run_id = run.get("agent_run_id")
            agent_data = hydrated_runs.get(agent_run_id) if isinstance(agent_run_id, str) else None
            if agent_data is not None:
                run["agent_run"] = agent_data
                run["agent_status"] = agent_data.get("status")
                if _has_pending_approval_in_hydrated_run(agent_data):
                    has_pending_approval = True

            for message in run.get("messages", []) or []:
                if not isinstance(message, dict):
                    continue
                if message.get("role") == "assistant" and isinstance(agent_run_id, str) and agent_run_id:
                    message["agent_run_id"] = agent_run_id
                    if agent_data is not None:
                        message["agent_status"] = agent_data.get("status")
                        message["agent_run"] = agent_data
                        if agent_data.get("access_denied"):
                            message["content"] = ""
                            message["citations"] = []
                            message["agent_access_denied"] = True
                            message["agent_access_denied_reason"] = agent_data.get("access_denied_reason")
                            continue
                        message["agent_access_denied"] = False
                        if run.get("contains_runtime_logs") or not message.get("content"):
                            message["content"] = agent_data.get("result") or ""
                        if agent_data.get("citations") and (
                            run.get("contains_runtime_logs") or not message.get("citations")
                        ):
                            message["citations"] = list(agent_data["citations"])
                        continue
                    if run.get("contains_runtime_logs"):
                        message["content"] = ""
                        message["citations"] = []
                        message["agent_access_denied"] = True
                        message["agent_access_denied_reason"] = "关联的运行日志诊断记录不可访问"
                        continue

                citations = message.get("citations", []) or []
                base_ids = list(
                    {
                        citation["knowledge_base_id"]
                        for citation in citations
                        if isinstance(citation, dict) and citation.get("knowledge_base_id")
                    }
                )
                access_key = tuple(sorted(base_ids))
                if access_key not in citation_access:
                    try:
                        await accessible_knowledge_base_ids(auth, base_ids)
                        citation_access[access_key] = True
                    except CustomException:
                        citation_access[access_key] = False
                if not citation_access[access_key]:
                    message["citations"] = []
        session_dict["runs"] = runs
    messages = _extract_messages(runs)
    for msg in messages:
        created_at = msg.pop("created_at", None)
        msg["created_time"] = _unix_to_datetime(created_at)
    session_name = session_data.get("session_name") if session_data else None

    result: dict[str, Any] = {
        **session_dict,
        "id": session_dict.get("session_id"),
        "title": session_name or session_dict.get("session_id", "")[:8] or "未命名会话",
        "created_time": _unix_to_datetime(session_dict.get("created_at")),
        "updated_time": _unix_to_datetime(session_dict.get("updated_at")),
        "message_count": len(messages),
        "messages": messages,
        "has_pending_approval": has_pending_approval,
    }

    result["team_name"] = None
    summary = session_dict.get("summary")
    if summary:
        result["summary"] = summary.get("summary") if isinstance(summary, dict) else str(summary)
    return result


def _unix_to_datetime(timestamp: int | None) -> str | None:
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, OSError):
        return None


def _extract_messages(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        run_id = run_identifier(run)
        created_at = run.get("created_at")
        for index, msg in enumerate(run.get("messages", []) or []):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role in ("user", "assistant"):
                entry: dict[str, Any] = {
                    # 旧记录的 runs 只有消息内容，用 run 级信息补出稳定 id 与时间。
                    "id": msg.get("id") or f"{run_id}-{index}",
                    "run_id": run_id,
                    "role": role,
                    "content": msg.get("content", ""),
                    "created_at": msg.get("created_at") or created_at,
                    "citations": msg.get("citations", []),
                }
                if role == "assistant":
                    for extra_key in (
                        "agent_run_id",
                        "agent_status",
                        "agent_run",
                        "agent_access_denied",
                        "agent_access_denied_reason",
                    ):
                        if extra_key in msg:
                            entry[extra_key] = msg[extra_key]
                messages.append(entry)
    return messages


def _merge_citations(
    existing: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {str(item["id"]): item for item in existing if isinstance(item, dict) and "id" in item}
    order = [str(item["id"]) for item in existing if isinstance(item, dict) and "id" in item]
    for item in incoming:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or (len(order) + 1))
        if cid not in by_id:
            order.append(cid)
        by_id[cid] = {**item, "id": cid}
    return [by_id[cid] for cid in order]


class ChatService:
    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth

    async def chat_query(
        self, query: ChatQuerySchema, structured: bool = False
    ) -> AsyncGenerator[str | dict[str, Any], None]:
        """统一主对话入口：所有消息均经由 agent/public.py 的 chat_agent 模式流式执行。"""
        is_superuser = getattr(getattr(self.auth, "user", None), "is_superuser", False) is True
        has_files = bool(query.files)
        explicit_log = (
            query.use_runtime_logs is True or query.log_query is not None or bool(query.log_context_id)
        )
        if query.use_runtime_logs is False and query.log_query is None and not query.log_context_id:
            use_runtime_logs = False
        else:
            use_runtime_logs = should_trigger_log_routing(
                is_superuser=is_superuser,
                has_session_id=bool(getattr(self.auth, "session_id", None)),
                message=query.message,
                explicit_log=explicit_log,
                has_knowledge_bases=bool(query.knowledge_base_ids),
                has_files=has_files,
            )

        try:
            # 1. 先检查配置、知识库权限与同会话待审批拦截，避免无效请求创建空会话。
            knowledge_base_ids = await accessible_knowledge_base_ids(self.auth, query.knowledge_base_ids)
            await load_runtime_chat_model_config(self.auth)
            config_error = await self._validate_ai_config()
            if config_error:
                err_event = {
                    "type": "error",
                    "message": config_error,
                    "error_code": "model_config_invalid",
                    "status_code": 503,
                }
                yield err_event if structured else config_error
                return

            if query.session_id and self._should_persist_session():
                if await agent_public.has_pending_approval_in_session(self.auth, query.session_id):
                    raise CustomException(
                        msg="当前会话存在待处理的写操作审批，请先批准或拒绝后再继续提问",
                        status_code=409,
                        data={"error_code": "pending_approval_required"},
                    )

            extra_user_hint = await self._build_log_filter_hint(query)

            # 2. 收集本轮上下文（内置导航文档、个人资料白名单、历史、相关性筛选记忆），然后释放 DB 事务。
            builtin_nav_context: list[dict[str, Any]] = []
            if not knowledge_base_ids:
                nav_docs = await KeywordKnowledgeRetriever().retrieve(
                    query=query.message,
                    user_id=self._get_user_id(),
                    scope_id=self._get_scope_id(),
                    session_id=query.session_id,
                    files=None,
                )
                builtin_nav_context = [
                    {"name": str(doc.metadata.get("name") or ""), "content": doc.content}
                    for doc in nav_docs
                ]

            attachment_citations = _build_attachment_citations(query.files)
            user_profile = rag._extract_user_profile(getattr(self.auth, "user", None))
            session_history = (
                await self._load_session_history(query.session_id)
                if query.session_id and self._get_db() is not None
                else []
            )
            relevant_memories: list[dict[str, Any]] = []
            if not use_runtime_logs and self._get_db() is not None and getattr(self.auth, "user", None) is not None:
                relevant_memories = await self._load_relevant_memories(query.message)

            crud = ChatSessionCRUD(self.auth) if self._should_persist_session() else None
            active_session_id = (
                await self._ensure_session_id(crud, query.session_id, title=query.message[:20])
                if crud is not None
                else self._ensure_runtime_session_id(query.session_id)
            )
            db = self._get_db()
            if crud is not None and not query.session_id and db is not None:
                await db.commit()
            elif db is not None:
                await db.rollback()

            chat_run_id = uuid4().hex
            agent_run_id: str | None = None
            has_log_tool = use_runtime_logs
            has_write_tools = False
            memory_eligible = False
            used_tool_count = 0
            last_seq = 0
            cumulative_citations: list[dict[str, Any]] = []
            last_emitted_citations: list[dict[str, Any]] = []
            current_chunk_model_call: int | None = None
            response_chunks: list[str] = []
            streamed_final_chunks = False

            async with aclosing(
                agent_public.create_and_stream_chat_agent(
                    self.auth,
                    message=query.message,
                    request_id=query.request_id,
                    chat_session_id=active_session_id,
                    chat_run_id=chat_run_id,
                    knowledge_base_ids=knowledge_base_ids,
                    use_runtime_logs=use_runtime_logs,
                    allow_write_tools=query.allow_write_tools,
                    session_history=session_history,
                    files=query.files,
                    builtin_nav_context=builtin_nav_context,
                    user_profile=user_profile,
                    memories=relevant_memories,
                    auto_load_memories=False,
                    extra_user_hint=extra_user_hint,
                )
            ) as events:
                async for raw_event in events:
                    event_type = raw_event.get("type")
                    seq = raw_event.get("seq")
                    if isinstance(seq, int):
                        last_seq = max(last_seq, seq)

                    if event_type == "run_created":
                        agent_run_id = str(raw_event.get("agent_run_id") or raw_event.get("run_id") or "")
                        has_log_tool = bool(raw_event.get("has_log_tool", use_runtime_logs))
                        has_write_tools = bool(raw_event.get("has_write_tools", False))
                        memory_eligible = bool(raw_event.get("memory_eligible", False))
                        if structured:
                            yield {
                                "type": "agent_run",
                                "agent_run_id": agent_run_id,
                                "run_id": chat_run_id,
                                "session_id": active_session_id,
                                "status": raw_event.get("status", "pending"),
                                "mode": raw_event.get("mode", "chat_agent"),
                                "use_runtime_logs": has_log_tool,
                                "memory_eligible": memory_eligible,
                            }
                            if attachment_citations and not has_log_tool:
                                last_emitted_citations = list(attachment_citations)
                                yield {"type": "citations", "citations": list(attachment_citations)}
                        continue

                    if event_type in {"started", "recovering"}:
                        if structured:
                            yield {
                                "type": "stage",
                                "stage": "preparing" if event_type == "started" else "analyzing",
                            }
                        continue

                    if event_type == "model_call":
                        if structured:
                            yield {
                                "type": "stage",
                                "stage": "analyzing" if used_tool_count else "generating",
                            }
                        continue

                    if event_type == "tool_started":
                        used_tool_count += 1
                        streamed_final_chunks = False
                        tool_data = raw_event.get("data") or {}
                        tool_name = str(tool_data.get("name") or "")
                        if tool_name == "query_runtime_logs":
                            has_log_tool = True
                            memory_eligible = False
                        if structured:
                            yield {
                                "type": "stage",
                                "stage": "querying_logs" if tool_name == "query_runtime_logs" else "retrieving",
                            }
                            yield {
                                "type": "tool_started",
                                "agent_run_id": agent_run_id,
                                "seq": raw_event.get("seq"),
                                "created_at": raw_event.get("created_at"),
                                "message": raw_event.get("message", ""),
                                "data": tool_data,
                            }
                        continue

                    if event_type == "tool_completed":
                        tool_data = raw_event.get("data") or {}
                        tool_citations = tool_data.get("citations") or []
                        if isinstance(tool_citations, list) and tool_citations:
                            cumulative_citations = _merge_citations(cumulative_citations, tool_citations)
                        if structured:
                            yield {
                                "type": "tool_completed",
                                "agent_run_id": agent_run_id,
                                "seq": raw_event.get("seq"),
                                "created_at": raw_event.get("created_at"),
                                "message": raw_event.get("message", ""),
                                "data": tool_data,
                            }
                            if cumulative_citations:
                                last_emitted_citations = list(cumulative_citations)
                                yield {"type": "citations", "citations": list(cumulative_citations)}
                            yield {"type": "stage", "stage": "analyzing"}
                        continue

                    if event_type == "analysis":
                        if structured:
                            yield {
                                "type": "analysis",
                                "agent_run_id": agent_run_id,
                                "seq": raw_event.get("seq"),
                                "created_at": raw_event.get("created_at"),
                                "message": raw_event.get("message", ""),
                                "data": raw_event.get("data") or {},
                            }
                        continue

                    if event_type == "chunk":
                        content = raw_event.get("content")
                        if not isinstance(content, str) or not content:
                            continue
                        model_call = raw_event.get("model_call")
                        if model_call != current_chunk_model_call:
                            response_chunks = []
                            current_chunk_model_call = model_call
                        response_chunks.append(content)
                        streamed_final_chunks = True
                        if structured:
                            yield {
                                "type": "chunk",
                                "content": content,
                                "agent_run_id": agent_run_id,
                                **({"model_call": model_call} if model_call is not None else {}),
                            }
                        else:
                            yield content
                        continue

                    if event_type == "approval_required":
                        memory_eligible = False
                        has_write_tools = True
                        if structured:
                            yield {
                                "type": "approval_required",
                                "agent_run_id": agent_run_id,
                                "seq": raw_event.get("seq"),
                                "created_at": raw_event.get("created_at"),
                                "message": raw_event.get("message", ""),
                                "data": raw_event.get("data") or {},
                            }
                        if crud is not None:
                            saved = await crud.append_run_crud(
                                session_id=active_session_id,
                                message=query.message,
                                response="",
                                citations=None,
                                langsmith_run_id=raw_event.get("langsmith_run_id"),
                                run_id=chat_run_id,
                                agent_run_id=agent_run_id,
                                agent_status="awaiting_approval",
                                contains_runtime_logs=has_log_tool,
                                enqueue_memory=False,
                            )
                            if saved is False:
                                raise CustomException(msg="保存审批状态失败")
                            db = self._get_db()
                            if db is not None:
                                await db.commit()
                        if structured:
                            yield {
                                "type": "done",
                                "session_id": active_session_id,
                                "run_id": chat_run_id,
                                "agent_run_id": agent_run_id,
                                "status": "awaiting_approval",
                                "last_seq": last_seq,
                            }
                        return

                    if event_type in _APPROVAL_EVENT_STATUS:
                        if structured:
                            yield {
                                "type": "approval_resolved",
                                "agent_run_id": agent_run_id,
                                "seq": raw_event.get("seq"),
                                "created_at": raw_event.get("created_at"),
                                "message": raw_event.get("message", ""),
                                "event_type": event_type,
                                "status": _APPROVAL_EVENT_STATUS[event_type],
                                "data": raw_event.get("data") or {},
                            }
                        continue

                    if event_type == "succeeded":
                        final_result = str(raw_event.get("result") or "".join(response_chunks))
                        raw_citations = raw_event.get("citations")
                        if isinstance(raw_citations, list) and raw_citations:
                            final_citations = raw_citations
                        elif cumulative_citations:
                            final_citations = list(cumulative_citations)
                        elif not has_log_tool:
                            final_citations = list(attachment_citations)
                        else:
                            final_citations = []

                        if not final_result.strip():
                            empty_msg = "AI 服务没有返回内容，请检查模型配置后重试。"
                            yield (
                                {
                                    "type": "error",
                                    "message": empty_msg,
                                    "error_code": "model_empty_response",
                                    "status_code": 502,
                                }
                                if structured
                                else empty_msg
                            )
                            return

                        if not streamed_final_chunks:
                            if structured:
                                yield {"type": "chunk", "content": final_result, "agent_run_id": agent_run_id}
                            else:
                                yield final_result
                        if structured and final_citations and final_citations != last_emitted_citations:
                            last_emitted_citations = list(final_citations)
                            yield {"type": "citations", "citations": list(final_citations)}

                        if crud is not None:
                            can_enqueue_memory = memory_eligible and not has_log_tool and not has_write_tools
                            saved = await crud.append_run_crud(
                                session_id=active_session_id,
                                message=query.message,
                                response=final_result,
                                citations=final_citations if (structured and not has_log_tool) else None,
                                langsmith_run_id=raw_event.get("langsmith_run_id"),
                                run_id=chat_run_id,
                                agent_run_id=agent_run_id,
                                agent_status="succeeded",
                                contains_runtime_logs=has_log_tool,
                                enqueue_memory=can_enqueue_memory,
                            )
                            if saved is False:
                                raise CustomException(msg="保存回答失败")
                            db = self._get_db()
                            if db is not None:
                                await db.commit()
                            if bool(getattr(crud, "enqueued_memory_job", False)):
                                self._trigger_memory_extraction()

                        if structured:
                            yield {
                                "type": "done",
                                "session_id": active_session_id,
                                "run_id": crud.last_run_id if crud is not None else chat_run_id,
                                "agent_run_id": agent_run_id,
                                "status": "succeeded",
                                "result": final_result,
                                "citations": final_citations,
                                "last_seq": last_seq,
                            }
                        return

                    if event_type == "failed":
                        raw_fail_data = raw_event.get("data")
                        fail_data: dict[str, Any] = raw_fail_data if isinstance(raw_fail_data, dict) else {}
                        err_msg = str(
                            raw_event.get("error") or raw_event.get("message") or "处理请求或保存回答失败，请稍后重试。"
                        )
                        err_payload: dict[str, Any] = {
                            "type": "error",
                            "message": err_msg,
                            "agent_run_id": agent_run_id,
                            "status": "failed",
                        }
                        for key in ("error_code", "retry_after", "status_code", "code"):
                            if key in fail_data:
                                err_payload[key] = fail_data[key]
                        yield err_payload if structured else err_msg
                        return

                    if event_type == "cancelled":
                        if structured:
                            yield {
                                "type": "cancelled",
                                "agent_run_id": agent_run_id,
                                "status": "cancelled",
                                "message": raw_event.get("message", ""),
                            }
                        return
        except CustomException as exc:
            db = self._get_db()
            if db is not None:
                await db.rollback()
            err_payload = {
                "type": "error",
                "message": exc.msg,
                "status_code": exc.status_code,
                "code": exc.code,
                **(exc.data if isinstance(exc.data, dict) else {}),
            }
            yield err_payload if structured else exc.msg
        except Exception:
            logger.warning("聊天查询失败，不记录用户内容或模型异常详情")
            db = self._get_db()
            if db is not None:
                await db.rollback()
            message = "处理请求或保存回答失败，请稍后重试。"
            yield {"type": "error", "message": message} if structured else message

    async def stream_agent_run(
        self, run_id: str, *, after_seq: int = 0
    ) -> AsyncGenerator[dict[str, Any], None]:
        """重放并实时跟随单个 Agent 任务事件流，用于审批后恢复续流与断线重连。"""
        used_tool_count = 0
        last_seq = max(0, after_seq)
        cumulative_citations: list[dict[str, Any]] = []

        async with aclosing(
            agent_public.stream_agent_events(self.auth, run_id, after_seq=after_seq)
        ) as events:
            async for raw_event in events:
                event_type = raw_event.get("type")
                seq = raw_event.get("seq")
                if isinstance(seq, int):
                    last_seq = max(last_seq, seq)

                if event_type in {"started", "recovering"}:
                    yield {"type": "stage", "stage": "analyzing"}
                    continue

                if event_type == "model_call":
                    yield {"type": "stage", "stage": "analyzing" if used_tool_count else "generating"}
                    continue

                if event_type == "tool_started":
                    used_tool_count += 1
                    tool_data = raw_event.get("data") or {}
                    tool_name = str(tool_data.get("name") or "")
                    yield {
                        "type": "stage",
                        "stage": "querying_logs" if tool_name == "query_runtime_logs" else "retrieving",
                    }
                    yield {
                        "type": "tool_started",
                        "agent_run_id": run_id,
                        "seq": raw_event.get("seq"),
                        "created_at": raw_event.get("created_at"),
                        "message": raw_event.get("message", ""),
                        "data": tool_data,
                    }
                    continue

                if event_type == "tool_completed":
                    tool_data = raw_event.get("data") or {}
                    tool_citations = tool_data.get("citations") or []
                    if isinstance(tool_citations, list) and tool_citations:
                        cumulative_citations = _merge_citations(cumulative_citations, tool_citations)
                    yield {
                        "type": "tool_completed",
                        "agent_run_id": run_id,
                        "seq": raw_event.get("seq"),
                        "created_at": raw_event.get("created_at"),
                        "message": raw_event.get("message", ""),
                        "data": tool_data,
                    }
                    if cumulative_citations:
                        yield {"type": "citations", "citations": list(cumulative_citations)}
                    yield {"type": "stage", "stage": "analyzing"}
                    continue

                if event_type == "analysis":
                    yield {
                        "type": "analysis",
                        "agent_run_id": run_id,
                        "seq": raw_event.get("seq"),
                        "created_at": raw_event.get("created_at"),
                        "message": raw_event.get("message", ""),
                        "data": raw_event.get("data") or {},
                    }
                    continue

                if event_type == "chunk":
                    content = raw_event.get("content")
                    if isinstance(content, str) and content:
                        yield {
                            "type": "chunk",
                            "content": content,
                            "agent_run_id": run_id,
                            **(
                                {"model_call": raw_event["model_call"]}
                                if raw_event.get("model_call") is not None
                                else {}
                            ),
                        }
                    continue

                if event_type == "approval_required":
                    yield {
                        "type": "approval_required",
                        "agent_run_id": run_id,
                        "seq": raw_event.get("seq"),
                        "created_at": raw_event.get("created_at"),
                        "message": raw_event.get("message", ""),
                        "data": raw_event.get("data") or {},
                    }
                    yield {
                        "type": "done",
                        "session_id": raw_event.get("chat_session_id"),
                        "run_id": raw_event.get("chat_run_id"),
                        "agent_run_id": run_id,
                        "status": "awaiting_approval",
                        "last_seq": last_seq,
                    }
                    return

                if event_type in _APPROVAL_EVENT_STATUS:
                    yield {
                        "type": "approval_resolved",
                        "agent_run_id": run_id,
                        "seq": raw_event.get("seq"),
                        "created_at": raw_event.get("created_at"),
                        "message": raw_event.get("message", ""),
                        "event_type": event_type,
                        "status": _APPROVAL_EVENT_STATUS[event_type],
                        "data": raw_event.get("data") or {},
                    }
                    continue

                if event_type == "succeeded":
                    final_result = str(raw_event.get("result") or "")
                    final_citations = raw_event.get("citations") or list(cumulative_citations)
                    chat_session_id = raw_event.get("chat_session_id")
                    use_runtime_logs = bool(raw_event.get("use_runtime_logs"))
                    if chat_session_id and self._should_persist_session():
                        await ChatSessionCRUD(self.auth).update_agent_run_crud(
                            session_id=str(chat_session_id),
                            agent_run_id=run_id,
                            agent_status="succeeded",
                            response=final_result,
                            citations=final_citations if not use_runtime_logs else None,
                            langsmith_run_id=raw_event.get("langsmith_run_id"),
                            contains_runtime_logs=use_runtime_logs,
                        )
                        db = self._get_db()
                        if db is not None:
                            await db.commit()
                    if final_citations:
                        yield {"type": "citations", "citations": list(final_citations)}
                    yield {
                        "type": "done",
                        "session_id": chat_session_id,
                        "run_id": raw_event.get("chat_run_id"),
                        "agent_run_id": run_id,
                        "status": "succeeded",
                        "result": final_result,
                        "citations": list(final_citations),
                        "last_seq": last_seq,
                    }
                    return

                if event_type == "failed":
                    chat_session_id = raw_event.get("chat_session_id")
                    if chat_session_id and self._should_persist_session():
                        await ChatSessionCRUD(self.auth).update_agent_run_crud(
                            session_id=str(chat_session_id),
                            agent_run_id=run_id,
                            agent_status="failed",
                            contains_runtime_logs=bool(raw_event.get("use_runtime_logs")),
                        )
                        db = self._get_db()
                        if db is not None:
                            await db.commit()
                    raw_fail_data = raw_event.get("data")
                    fail_data: dict[str, Any] = raw_fail_data if isinstance(raw_fail_data, dict) else {}
                    yield {
                        "type": "error",
                        "agent_run_id": run_id,
                        "status": "failed",
                        "message": str(raw_event.get("error") or raw_event.get("message") or "任务执行失败"),
                        **{k: v for k, v in fail_data.items() if k in {"error_code", "retry_after"}},
                    }
                    return

                if event_type == "cancelled":
                    chat_session_id = raw_event.get("chat_session_id")
                    if chat_session_id and self._should_persist_session():
                        await ChatSessionCRUD(self.auth).update_agent_run_crud(
                            session_id=str(chat_session_id),
                            agent_run_id=run_id,
                            agent_status="cancelled",
                            contains_runtime_logs=bool(raw_event.get("use_runtime_logs")),
                        )
                        db = self._get_db()
                        if db is not None:
                            await db.commit()
                    yield {
                        "type": "cancelled",
                        "agent_run_id": run_id,
                        "status": "cancelled",
                        "message": raw_event.get("message", ""),
                    }
                    return

    async def chat_non_stream(
        self,
        message: str,
        session_id: str | None,
        knowledge_base_ids: list[int] | None = None,
        log_context_id: str | None = None,
        use_runtime_logs: bool | None = None,
        allow_write_tools: bool = True,
    ) -> dict[str, Any]:
        query = ChatQuerySchema(
            message=message,
            session_id=session_id,
            files=None,
            request_id=None,
            knowledge_base_ids=knowledge_base_ids or [],
            log_query=None,
            log_context_id=log_context_id,
            use_runtime_logs=use_runtime_logs,
            allow_write_tools=allow_write_tools,
        )
        chunks: list[str] = []
        current_model_call: int | None = None
        function_calls: list[dict[str, Any]] = []
        done_event: dict[str, Any] | None = None
        approval_summary: str | None = None

        async for event in self.chat_query(query, structured=True):
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type == "error":
                status_code = int(event.get("status_code") or 500)
                code = int(event.get("code") or 10000)
                err_data = (
                    {"error_code": event["error_code"]}
                    if isinstance(event.get("error_code"), str)
                    else None
                )
                raise CustomException(
                    msg=str(event.get("message") or "抱歉，处理您的请求时出现错误，请稍后重试。"),
                    code=code,
                    status_code=status_code,
                    data=err_data,
                )
            if event_type == "tool_started":
                tool_data = event.get("data") or {}
                function_calls.append(
                    {
                        "name": str(tool_data.get("name") or ""),
                        "arguments": tool_data.get("arguments") or {},
                    }
                )
            elif event_type == "approval_required":
                approval_summary = str(event.get("message") or "需要批准写操作后继续执行")
            elif event_type == "chunk":
                model_call = event.get("model_call")
                if model_call != current_model_call:
                    chunks = []
                    current_model_call = model_call
                chunks.append(str(event.get("content") or ""))
            elif event_type == "done":
                done_event = event

        if done_event is None:
            raise CustomException(
                msg="AI 服务没有返回内容，请检查模型配置后重试。",
                status_code=502,
                data={"error_code": "model_empty_response"},
            )

        status = str(done_event.get("status") or "succeeded")
        if status == "awaiting_approval":
            response_text = approval_summary or "需要批准写操作后继续执行"
            return {
                "response": response_text,
                "session_id": str(done_event.get("session_id") or ""),
                "function_calls": function_calls or None,
                "action": None,
                "agent_run_id": done_event.get("agent_run_id"),
                "status": "awaiting_approval",
            }

        response_text = str(done_event.get("result") or "".join(chunks))
        if not response_text.strip():
            raise CustomException(
                msg="AI 服务没有返回内容，请检查模型配置后重试。",
                status_code=502,
                data={"error_code": "model_empty_response"},
            )
        return {
            "response": response_text,
            "session_id": str(done_event.get("session_id") or ""),
            "function_calls": function_calls or None,
            "action": self._extract_action(response_text),
            "agent_run_id": done_event.get("agent_run_id"),
            "status": status,
        }

    async def _build_log_filter_hint(self, query: ChatQuerySchema) -> str | None:
        hints: list[str] = []
        if query.log_query is not None:
            hints.append(
                f"用户指定了运行日志过滤条件，请在调用 query_runtime_logs 时优先采用：{redact_log_text(query.log_query.model_dump_json())}"
            )
        user_id = getattr(getattr(self.auth, "user", None), "id", None)
        session_id = getattr(self.auth, "session_id", None)
        redis = getattr(self.auth, "redis", None)
        if query.log_context_id and redis is not None and isinstance(user_id, int) and isinstance(session_id, str) and session_id:
            owner = (user_id, session_id)
            previous_query = await log_query_contexts.get(redis, query.log_context_id, owner)
            hints.append(
                f"上次只读日志查询条件（非日志证据）：{previous_query.model_dump_json()}。仅供补全本次工具参数，本轮仍须实际调用 query_runtime_logs。"
            )
        return "\n".join(hints) if hints else None

    async def _load_session_history(self, session_id: str) -> list[dict[str, Any]]:
        db = self._get_db()
        if db is None:
            return []
        try:
            result = await db.execute(
                select(ChatSessionModel).where(
                    ChatSessionModel.session_id == session_id,
                    ChatSessionModel.user_id == self._get_user_id(),
                    ChatSessionModel.is_deleted.is_(False),
                )
            )
            obj = result.scalars().first()
            if not obj or not obj.runs:
                return []
            history: list[dict[str, Any]] = []
            for run in list(obj.runs or [])[-5:]:
                if not isinstance(run, dict) or run.get("contains_runtime_logs"):
                    continue
                for msg in run.get("messages", []) or []:
                    if not isinstance(msg, dict):
                        continue
                    role = msg.get("role")
                    content = str(msg.get("content") or "").strip()
                    if role in ("user", "assistant") and content:
                        history.append({"role": role, "content": rag._clip(content, rag.MAX_HISTORY_CHARS)})
            return history
        except Exception as exc:
            logger.warning("获取会话历史失败 (非致命): {}", exc)
            return []

    async def _load_relevant_memories(self, message: str) -> list[dict[str, Any]]:
        db = self._get_db()
        if db is None:
            return []
        try:
            all_memories = await MemoryService.for_user(db, self._get_user_id()).get_active_memories()
            return rag.select_relevant_memories(message, all_memories)
        except Exception as exc:
            logger.warning("获取长期记忆失败 (非致命): {}", exc)
            return []

    async def _ensure_session_id(
        self, crud: ChatSessionCRUD | None, session_id: str | None, title: str = "新对话"
    ) -> str:
        if session_id:
            return session_id
        if crud is None:
            return self._generate_ephemeral_session_id()
        session = await crud.create_crud(data=ChatSessionCreateSchema(title=title))
        if not session:
            raise CustomException(msg="创建会话失败")
        return session.session_id

    def _ensure_runtime_session_id(self, session_id: str | None) -> str:
        return session_id or self._generate_ephemeral_session_id()

    def _trigger_memory_extraction(self) -> None:
        """对话记录和提取任务提交后，唤醒工作进程。"""
        wake_memory_worker()

    def _should_persist_session(self) -> bool:
        return getattr(self.auth, "user", None) is not None and self._get_db() is not None

    def _get_db(self) -> Any | None:
        return getattr(self.auth, "db", None)

    @staticmethod
    def _generate_ephemeral_session_id() -> str:
        return f"guest-{uuid4().hex}"

    @staticmethod
    async def _validate_ai_config() -> str | None:
        config = get_active_chat_model_config()
        api_key = config.api_key.strip()
        model = config.model.strip()
        base_url = config.base_url.strip()
        if not api_key or api_key == "your_api_key":
            return "AI 服务未配置有效 API Key，请先在模型配置中填写。"
        if not model:
            return "AI 服务未配置对话模型，请先在模型配置中填写模型名称。"
        if not base_url:
            return "AI 服务未配置接口地址，请先在模型配置中填写。"
        try:
            await async_validate_model_base_url(base_url)
        except ValueError:
            return "AI 服务接口地址不符合安全策略，请检查主机白名单配置。"
        return None

    def _get_user_id(self) -> str:
        user_id = getattr(getattr(self.auth, "user", None), "id", None)
        return str(user_id) if user_id is not None else "anonymous"

    def _get_scope_id(self) -> str:
        return self._get_user_id()

    async def get_model_config(self) -> AiModelConfigOutSchema:
        return await get_runtime_model_config(self.auth)

    async def list_provider_models(self, data: AiModelListRequestSchema) -> list[str]:
        return await list_runtime_provider_models(self.auth, data)

    async def update_model_config(self, data: AiModelConfigUpdateSchema) -> AiModelConfigOutSchema:
        return await update_runtime_model_config(self.auth, data)

    async def update_embedding_model_config(self, data: AiEmbeddingModelConfigUpdateSchema) -> AiModelConfigOutSchema:
        return await update_runtime_embedding_model_config(self.auth, data)

    @staticmethod
    def _extract_action(response_text: str) -> dict[str, Any] | None:
        try:
            text = response_text.strip()
            if text.startswith("{") and text.endswith("}"):
                return json.loads(text)
            if "```json" in text:
                json_start = text.find("```json") + 7
                json_end = text.find("```", json_start)
                if json_end > json_start:
                    action = json.loads(text[json_start:json_end].strip())
                    return action if isinstance(action, dict) else None
        except (json.JSONDecodeError, Exception):
            pass
        return ChatService._parse_action_from_response(response_text)

    @staticmethod
    def _parse_action_from_response(response_text: str) -> dict[str, Any] | None:
        route_config = {
            "用户管理": {"path": "/system/user", "name": "用户管理"},
            "角色管理": {"path": "/system/role", "name": "角色管理"},
            "菜单管理": {"path": "/system/menu", "name": "菜单管理"},
            "系统日志": {"path": "/system/log", "name": "系统日志"},
        }
        navigation_keywords = ["跳转", "打开", "进入", "前往", "去", "浏览", "查看"]
        if not any(keyword in response_text for keyword in navigation_keywords):
            return None
        for page_name, route_info in route_config.items():
            if page_name in response_text:
                return {"type": "navigate", **route_info}
        keyword_mapping = {
            "用户": route_config["用户管理"],
            "角色": route_config["角色管理"],
            "菜单": route_config["菜单管理"],
            "日志": route_config["系统日志"],
        }
        for keyword, route_info in keyword_mapping.items():
            if keyword in response_text:
                return {"type": "navigate", **route_info}
        return None

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        session = await ChatSessionCRUD(self.auth).get_by_id_crud(session_id=session_id)
        return await _format_session_data(session, self.auth) if session else None

    async def create(self, data: ChatSessionCreateSchema) -> dict[str, Any] | None:
        session = await ChatSessionCRUD(self.auth).create_crud(data=data)
        return await _format_session_data(session, self.auth) if session else None

    async def page(
        self,
        page_no: int,
        page_size: int,
        search: ChatSessionQueryParam,
        order_by: list[dict[str, str]] | None = None,
    ) -> PageResultSchema[dict[str, Any]]:
        if page_no < 1 or page_size < 1:
            raise CustomException(msg="分页参数不合法")
        sessions, total = await ChatSessionCRUD(self.auth).page_crud(
            offset=(page_no - 1) * page_size,
            limit=page_size,
            search=search.__dict__ if search else None,
        )
        items = [await _format_session_data(session, self.auth) for session in sessions]
        return PageResultSchema(
            items=items,
            total=total,
            page_no=page_no,
            page_size=page_size,
            has_next=page_no * page_size < total,
        )

    async def update(self, session_id: str, data: ChatSessionUpdateSchema) -> bool:
        return await ChatSessionCRUD(self.auth).update_crud(session_id=session_id, data=data)

    async def delete(self, session_ids: list[str]) -> None:
        await ChatSessionCRUD(self.auth).delete_crud(session_ids=session_ids)
