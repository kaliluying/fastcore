"""Unified AI chat service orchestrating routing, context prep, streaming, and session CRUD."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.core.base_schema import AuthSchema, PageResultSchema
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.config import async_validate_model_base_url
from app.plugin.module_ai.config import settings as ai_settings
from app.plugin.module_ai.knowledge.public import accessible_knowledge_base_ids
from app.plugin.module_ai.memory.public import MemoryService
from app.plugin.module_ai.shared.runtime_logs import redact_log_text

from . import rag
from .crud import ChatSession, ChatSessionCRUD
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
from .service_formatting import (
    _extract_messages,
    _format_session_list_item,
    _has_pending_approval_in_hydrated_run,
    _unix_to_datetime,
    format_session_data_with_deps,
)
from .service_routing import (
    _RUNTIME_LOG_EN_INTENT,
    _RUNTIME_LOG_STATUS_CODE_INTENT,
    _RUNTIME_LOG_TYPE_NAME_INTENT,
    _RUNTIME_LOG_ZH_INTENT,
    _build_attachment_citations,
    extract_action,
    has_runtime_log_intent,
    parse_action_from_response,
    should_trigger_log_routing,
)
from .service_streaming import (
    collect_non_stream_response,
    project_chat_query_events,
    stream_agent_run_events,
)

__all__ = [
    "ChatService",
    "KeywordKnowledgeRetriever",
    "_RUNTIME_LOG_EN_INTENT",
    "_RUNTIME_LOG_STATUS_CODE_INTENT",
    "_RUNTIME_LOG_TYPE_NAME_INTENT",
    "_RUNTIME_LOG_ZH_INTENT",
    "_build_attachment_citations",
    "_extract_messages",
    "_format_session_data",
    "_format_session_list_item",
    "_has_pending_approval_in_hydrated_run",
    "_unix_to_datetime",
    "accessible_knowledge_base_ids",
    "agent_public",
    "has_runtime_log_intent",
    "load_runtime_chat_model_config",
    "should_trigger_log_routing",
    "wake_memory_worker",
]


async def _format_session_data(session: ChatSession, auth: AuthSchema | None = None) -> dict[str, Any]:
    return await format_session_data_with_deps(
        session,
        auth,
        hydrate_agent_runs_fn=agent_public.hydrate_agent_runs_for_session,
        accessible_kb_ids_fn=accessible_knowledge_base_ids,
    )


class ChatService:
    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth

    async def chat_query(
        self, query: ChatQuerySchema, structured: bool = False
    ) -> AsyncGenerator[str | dict[str, Any], None]:
        """统一主对话入口：所有消息均经由 agent/public.py 的 chat_agent 模式流式执行。"""
        is_superuser = getattr(getattr(self.auth, "user", None), "is_superuser", False) is True
        has_files = bool(query.files)
        explicit_log = query.use_runtime_logs is True or query.log_query is not None
        if query.use_runtime_logs is False and query.log_query is None:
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
            relevant_memories: list[dict[str, Any]] | None = None
            should_load_memories = (
                not use_runtime_logs
                and not query.allow_write_tools
                and self._get_db() is not None
                and getattr(self.auth, "user", None) is not None
            )
            if should_load_memories:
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
            events = agent_public.create_and_stream_chat_agent(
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
                memories=relevant_memories if relevant_memories is not None else [],
                auto_load_memories=False,
                extra_user_hint=extra_user_hint,
                skip_pending_approval_check=bool(query.session_id and self._should_persist_session()),
            )
            async with aclosing(
                project_chat_query_events(
                    events=events,
                    structured=structured,
                    query_message=query.message,
                    chat_run_id=chat_run_id,
                    active_session_id=active_session_id,
                    initial_use_runtime_logs=use_runtime_logs,
                    attachment_citations=attachment_citations,
                    crud=crud,
                    get_db=self._get_db,
                    on_memory_enqueued=self._trigger_memory_extraction,
                    has_files=has_files,
                )
            ) as projected:
                async for item in projected:
                    yield item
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
        async with aclosing(
            stream_agent_run_events(
                auth=self.auth,
                run_id=run_id,
                after_seq=after_seq,
                stream_events_fn=agent_public.stream_agent_events,
                crud_cls=ChatSessionCRUD,
                should_persist=self._should_persist_session(),
                get_db=self._get_db,
            )
        ) as projected:
            async for event in projected:
                yield event

    async def chat_non_stream(
        self,
        message: str,
        session_id: str | None,
        knowledge_base_ids: list[int] | None = None,
        use_runtime_logs: bool | None = None,
        allow_write_tools: bool = False,
    ) -> dict[str, Any]:
        query = ChatQuerySchema(
            message=message,
            session_id=session_id,
            files=None,
            request_id=None,
            knowledge_base_ids=knowledge_base_ids or [],
            log_query=None,
            use_runtime_logs=use_runtime_logs,
            allow_write_tools=allow_write_tools,
        )
        return await collect_non_stream_response(
            self.chat_query(query, structured=True),
            extract_action_fn=self._extract_action,
        )

    async def _build_log_filter_hint(self, query: ChatQuerySchema) -> str | None:
        if query.log_query is None:
            return None
        return (
            f"用户指定了运行日志过滤条件，请在调用 query_runtime_logs 时优先采用："
            f"{redact_log_text(query.log_query.model_dump_json())}"
        )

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
            candidate_runs = [run for run in list(obj.runs or [])[-5:] if isinstance(run, dict) and not run.get("contains_runtime_logs")]
            if not candidate_runs:
                return []
            # 实时复核关联 Agent 运行与引用知识库的访问权限，撤权/已删除知识库轮次严禁回流至模型上下文或追问改写。
            agent_run_ids = [
                str(run["agent_run_id"])
                for run in candidate_runs
                if isinstance(run.get("agent_run_id"), str) and run["agent_run_id"]
            ]
            hydrated_runs: dict[str, dict[str, Any]] = {}
            if agent_run_ids and getattr(self.auth, "user", None) is not None:
                hydrated_runs = await agent_public.hydrate_agent_runs_for_session(
                    self.auth,
                    session_id,
                    run_ids=agent_run_ids,
                )
            kb_access_cache: dict[tuple[int, ...], bool] = {}
            history: list[dict[str, Any]] = []
            for run in candidate_runs:
                agent_run_id = run.get("agent_run_id")
                if isinstance(agent_run_id, str) and agent_run_id:
                    agent_data = hydrated_runs.get(agent_run_id)
                    if agent_data is not None and agent_data.get("access_denied"):
                        continue
                # 兜底检查 runs[*].messages[*].citations 中的 knowledge_base_id（兼容无 agent_run_id 的历史记录）
                run_kb_ids: set[int] = set()
                for msg in run.get("messages", []) or []:
                    if not isinstance(msg, dict):
                        continue
                    for citation in msg.get("citations", []) or []:
                        if isinstance(citation, dict) and isinstance(citation.get("knowledge_base_id"), int):
                            run_kb_ids.add(citation["knowledge_base_id"])
                if run_kb_ids:
                    cache_key = tuple(sorted(run_kb_ids))
                    if cache_key not in kb_access_cache:
                        try:
                            await accessible_knowledge_base_ids(
                                self.auth.model_copy(update={"check_data_scope": True}),
                                list(cache_key),
                            )
                            kb_access_cache[cache_key] = True
                        except CustomException:
                            kb_access_cache[cache_key] = False
                    if not kb_access_cache[cache_key]:
                        continue
                for msg in run.get("messages", []) or []:
                    if not isinstance(msg, dict):
                        continue
                    role = msg.get("role")
                    content = str(msg.get("content") or "").strip()
                    if role in ("user", "assistant") and content:
                        history.append({"role": role, "content": rag._clip(content, rag.MAX_HISTORY_CHARS)})
            return history[-agent_public.MAX_HISTORY_MESSAGES :]
        except Exception as exc:
            logger.warning("获取会话历史失败 (非致命): error_type={}", type(exc).__name__)
            return []

    async def _load_relevant_memories(self, message: str) -> list[dict[str, Any]]:
        db = self._get_db()
        if db is None:
            return []
        try:
            all_memories = await MemoryService.for_user(db, self._get_user_id()).get_active_memories(
                limit=ai_settings.AI_MEMORY_MAX_PER_USER
            )
            return rag.select_relevant_memories(message, all_memories)
        except Exception as exc:
            logger.warning("获取长期记忆失败 (非致命): error_type={}", type(exc).__name__)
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
        return extract_action(response_text)

    @staticmethod
    def _parse_action_from_response(response_text: str) -> dict[str, Any] | None:
        return parse_action_from_response(response_text)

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
        pending_sessions = await agent_public.has_pending_approval_in_sessions(
            self.auth,
            [session.session_id for session in sessions],
        )
        items = [
            _format_session_list_item(
                session,
                has_pending_approval=session.session_id in pending_sessions,
            )
            for session in sessions
        ]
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
        if session_ids and getattr(self.auth, "user", None) is not None and self._get_db() is not None:
            await agent_public.cancel_runs_for_sessions(self.auth, session_ids)
