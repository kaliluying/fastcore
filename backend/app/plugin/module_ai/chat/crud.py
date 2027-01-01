from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, func, select, update

from app.core.base_crud import build_conditions
from app.core.base_schema import AuthSchema
from app.core.logger import logger
from app.plugin.module_ai.memory.public import has_extractable_user_statement
from app.plugin.module_ai.shared.runtime_logs import redact_log_text, redact_strong_secrets

from .model import ChatSessionModel, MemoryExtractionJobModel
from .schema import ChatSessionCreateSchema, ChatSessionUpdateSchema
from .tracing import normalize_langsmith_run_id

MAX_STORED_MESSAGE_CHARS = 8_000
MAX_STORED_RESPONSE_CHARS = 16_000
MAX_STORED_RUNS = 50


def run_identifier(run: dict[str, Any]) -> str:
    """保留旧回复的可寻址性，避免改写已保存的对话记录。"""
    return (
        run.get("run_id")
        or hashlib.sha256(json.dumps(run, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    )


@dataclass(slots=True)
class ChatSession:
    session_id: str
    user_id: str
    team_id: str | None = None
    session_data: dict[str, Any] = field(default_factory=dict)
    runs: list[dict[str, Any]] = field(default_factory=list)
    created_at: int | None = None
    updated_at: int | None = None
    agent_id: str | None = None
    workflow_id: str | None = None
    agent_data: dict[str, Any] | None = None
    team_data: dict[str, Any] | None = None
    workflow_data: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    summary: dict[str, Any] | str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "team_id": self.team_id,
            "workflow_id": self.workflow_id,
            "user_id": self.user_id,
            "session_data": self.session_data,
            "agent_data": self.agent_data,
            "team_data": self.team_data,
            "workflow_data": self.workflow_data,
            "metadata": self.metadata,
            "runs": self.runs,
            "summary": self.summary,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ChatSessionCRUD:
    """基于项目数据库的聊天会话数据层。"""

    def __init__(self, auth: AuthSchema) -> None:
        self.auth = auth
        self.db = auth.db
        self.user_id = str(auth.user.id) if auth and auth.user and auth.user.id is not None else "anonymous"
        self.team_id = None
        self.last_run_id: str | None = None
        self.enqueued_memory_job: bool = False

    async def get_by_id_crud(self, session_id: str) -> ChatSession | None:
        try:
            obj = await self._get_model(session_id)
            return self._to_session(obj) if obj else None
        except Exception as e:
            logger.error("获取聊天会话详情失败: {}", e)
            return None

    async def create_crud(self, data: ChatSessionCreateSchema) -> ChatSession | None:
        try:
            obj = ChatSessionModel(
                session_id=str(uuid.uuid4()),
                user_id=self.user_id,
                team_id=self.team_id,
                session_data={"session_name": data.title} if data.title else {},
                runs=[],
            )
            self.db.add(obj)
            await self.db.flush()
            await self.db.refresh(obj)
            return self._to_session(obj)
        except Exception as e:
            logger.exception("创建聊天会话失败: {}", e)
            return None

    async def page_crud(
        self,
        *,
        offset: int,
        limit: int,
        search: dict[str, Any] | None = None,
    ) -> tuple[list[ChatSession], int]:
        search = search or {}
        audit_conditions = {
            key: search[key]
            for key in ("created_time", "updated_time")
            if search.get(key) is not None
        }
        filters = [
            ChatSessionModel.user_id == self.user_id,
            *build_conditions(ChatSessionModel, audit_conditions),
        ]
        if title := search.get("title"):
            filters.append(ChatSessionModel.session_data["session_name"].as_string().like(f"%{title}%"))
        total = await self.db.scalar(select(func.count(ChatSessionModel.id)).where(*filters))
        result = await self.db.scalars(
            select(ChatSessionModel)
            .where(*filters)
            .order_by(ChatSessionModel.updated_time.desc(), ChatSessionModel.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [self._to_session(obj) for obj in result.all()], int(total or 0)

    async def update_crud(self, session_id: str, data: ChatSessionUpdateSchema) -> bool:
        try:
            obj = await self._get_model(session_id)
            if not obj:
                return False
            obj.session_data = {**(obj.session_data or {}), "session_name": data.title}
            await self.db.flush()
            return True
        except Exception as e:
            logger.error("更新聊天会话失败: {}", e)
            return False

    async def append_run_crud(
        self,
        *,
        session_id: str,
        message: str,
        response: str,
        citations: list[dict[str, Any]] | None = None,
        langsmith_run_id: str | None = None,
        run_id: str | None = None,
        agent_run_id: str | None = None,
        agent_status: str | None = None,
        contains_runtime_logs: bool = False,
        enqueue_memory: bool = True,
        has_files: bool = False,
    ) -> bool:
        try:
            conditions = (
                ChatSessionModel.session_id == session_id,
                ChatSessionModel.user_id == self.user_id,
                ChatSessionModel.is_deleted.is_(False),
            )
            # 读取前先获取写锁，SQLite 也不例外；仅保存期间持有此锁。
            await self.db.execute(
                update(ChatSessionModel)
                .where(*conditions)
                .values(runs=ChatSessionModel.runs)
                .execution_options(synchronize_session=False)
            )
            result = await self.db.execute(
                select(ChatSessionModel).where(*conditions).with_for_update().execution_options(populate_existing=True)
            )
            obj = result.scalars().first()
            if not obj:
                return False
            runs = list(obj.runs or [])
            self.last_run_id = run_id or uuid.uuid4().hex
            stored_user_message = (
                redact_log_text(message)[:MAX_STORED_MESSAGE_CHARS]
                if contains_runtime_logs
                else (
                    redact_strong_secrets(message)[:MAX_STORED_MESSAGE_CHARS]
                    if has_files
                    else message[:MAX_STORED_MESSAGE_CHARS]
                )
            )
            # 含运行日志的轮次绝不将日志报告正文或日志 citations 落盘到 ai_chat_session.runs，
            # 仅保存 agent_run_id 指针，回看时由 hydrate_agent_runs_for_session 实时复核超管权限。
            stored_response = (
                ""
                if contains_runtime_logs
                else (
                    redact_strong_secrets(response)[:MAX_STORED_RESPONSE_CHARS]
                    if has_files
                    else response[:MAX_STORED_RESPONSE_CHARS]
                )
            )
            assistant_entry: dict[str, Any] = {"role": "assistant", "content": stored_response}
            if not contains_runtime_logs and citations is not None:
                assistant_entry["citations"] = citations
            run_record: dict[str, Any] = {
                "run_id": self.last_run_id,
                "session_id": session_id,
                "team_id": self.team_id,
                "user_id": self.user_id,
                "langsmith_run_id": normalize_langsmith_run_id(langsmith_run_id),
                "content": stored_response,
                "created_at": int(time.time()),
                "messages": [
                    {"role": "user", "content": stored_user_message},
                    assistant_entry,
                ],
            }
            if agent_run_id:
                run_record["agent_run_id"] = agent_run_id
            if agent_status:
                run_record["agent_status"] = agent_status
            if contains_runtime_logs:
                run_record["contains_runtime_logs"] = True
            runs.append(run_record)
            dropped_run_ids = [
                str(item.get("run_id"))
                for item in runs[:-MAX_STORED_RUNS]
                if isinstance(item, dict) and item.get("run_id")
            ] if len(runs) > MAX_STORED_RUNS else []
            if dropped_run_ids:
                # 清理被截断移除的旧轮次尚未完成的提取任务，避免孤儿任务堆积。
                await self.db.execute(
                    delete(MemoryExtractionJobModel).where(
                        MemoryExtractionJobModel.run_id.in_(dropped_run_ids),
                        MemoryExtractionJobModel.user_id == self.user_id,
                    )
                )
            # ponytail: 限制 JSON 对话记录的大小；需要完整历史时再增加归档存储。
            obj.runs = runs[-MAX_STORED_RUNS:]
            self.enqueued_memory_job = bool(
                enqueue_memory and not contains_runtime_logs and has_extractable_user_statement(message)
            )
            if self.enqueued_memory_job:
                job_user_message = redact_log_text(message)[:MAX_STORED_MESSAGE_CHARS]
                self.db.add(
                    MemoryExtractionJobModel(
                        run_id=self.last_run_id,
                        session_id=session_id,
                        user_id=self.user_id,
                        user_message=job_user_message,
                        assistant_response="",
                    )
                )
            await self.db.flush()
            return True
        except Exception as e:
            logger.error("追加聊天历史失败: {}", e)
            return False

    async def update_agent_run_crud(
        self,
        *,
        session_id: str,
        agent_run_id: str,
        agent_status: str,
        response: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        langsmith_run_id: str | None = None,
        contains_runtime_logs: bool = False,
    ) -> bool:
        """在审批续流等异步终态完成后同步会话中的关联运行状态（含日志轮次绝不写入正文/引用）。"""
        try:
            conditions = (
                ChatSessionModel.session_id == session_id,
                ChatSessionModel.user_id == self.user_id,
                ChatSessionModel.is_deleted.is_(False),
            )
            await self.db.execute(
                update(ChatSessionModel)
                .where(*conditions)
                .values(runs=ChatSessionModel.runs)
                .execution_options(synchronize_session=False)
            )
            result = await self.db.execute(
                select(ChatSessionModel).where(*conditions).with_for_update().execution_options(populate_existing=True)
            )
            obj = result.scalars().first()
            if not obj:
                return False
            runs = [dict(item) if isinstance(item, dict) else item for item in (obj.runs or [])]
            matched = False
            changed = False
            for item in runs:
                if not isinstance(item, dict) or item.get("agent_run_id") != agent_run_id:
                    continue
                matched = True
                is_log_run = bool(item.get("contains_runtime_logs") or contains_runtime_logs)
                if item.get("agent_status") != agent_status:
                    item["agent_status"] = agent_status
                    changed = True
                if is_log_run and not item.get("contains_runtime_logs"):
                    item["contains_runtime_logs"] = True
                    changed = True
                if langsmith_run_id and not item.get("langsmith_run_id"):
                    normalized_id = normalize_langsmith_run_id(langsmith_run_id)
                    if normalized_id:
                        item["langsmith_run_id"] = normalized_id
                        changed = True
                if not is_log_run and response is not None:
                    clipped = response[:MAX_STORED_RESPONSE_CHARS]
                    if item.get("content") != clipped:
                        item["content"] = clipped
                        changed = True
                    messages = [dict(msg) if isinstance(msg, dict) else msg for msg in (item.get("messages") or [])]
                    assistant = next((msg for msg in messages if isinstance(msg, dict) and msg.get("role") == "assistant"), None)
                    if assistant is not None:
                        if assistant.get("content") != clipped:
                            assistant["content"] = clipped
                            changed = True
                        if citations is not None and assistant.get("citations") != citations:
                            assistant["citations"] = citations
                            changed = True
                    else:
                        messages.append(
                            {
                                "role": "assistant",
                                "content": clipped,
                                **({"citations": citations} if citations is not None else {}),
                            }
                        )
                        changed = True
                    item["messages"] = messages
                break
            if not matched or not changed:
                return False
            obj.runs = runs
            await self.db.flush()
            return True
        except Exception as e:
            logger.error("更新聊天关联 Agent 运行记录失败: {}", e)
            return False

    async def delete_crud(self, session_ids: list[str]) -> None:
        # 删除源会话前，先使删除操作与工作进程的最终事务串行执行。
        await self.db.execute(
            delete(MemoryExtractionJobModel).where(
                MemoryExtractionJobModel.session_id.in_(session_ids),
                MemoryExtractionJobModel.user_id == self.user_id,
            )
        )
        result = await self.db.execute(
            select(ChatSessionModel).where(
                ChatSessionModel.session_id.in_(session_ids),
                ChatSessionModel.user_id == self.user_id,
                ChatSessionModel.is_deleted.is_(False),
            )
        )
        for obj in result.scalars().all():
            obj.is_deleted = True
        await self.db.flush()

    async def _get_model(self, session_id: str) -> ChatSessionModel | None:
        result = await self.db.execute(
            select(ChatSessionModel).where(
                ChatSessionModel.session_id == session_id,
                ChatSessionModel.user_id == self.user_id,
                ChatSessionModel.is_deleted.is_(False),
            )
        )
        return result.scalars().first()

    @staticmethod
    def _to_session(obj: ChatSessionModel) -> ChatSession:
        return ChatSession(
            session_id=obj.session_id,
            user_id=obj.user_id,
            team_id=obj.team_id,
            session_data=obj.session_data or {},
            runs=obj.runs or [],
            created_at=int(obj.created_time.timestamp()) if obj.created_time else None,
            updated_at=int(obj.updated_time.timestamp()) if obj.updated_time else None,
        )
