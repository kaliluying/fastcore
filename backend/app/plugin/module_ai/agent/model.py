"""Diagnostic runs, their ordered progress and human-approved write actions."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base_model import MappedBase


class AgentRunModel(MappedBase):
    __tablename__ = "ai_agent_run"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id", name="uq_ai_agent_run_request"),
        Index("ix_ai_agent_run_owner", "user_id", "created_at"),
        Index("ix_ai_agent_run_claim", "status", "lease_until"),
    )

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    chat_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    chat_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    langsmith_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mode: Mapped[str] = mapped_column(
        String(16), default="diagnostic", server_default=text("'diagnostic'"), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    knowledge_base_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    use_runtime_logs: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allow_write_tools: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    model_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AgentEventModel(MappedBase):
    __tablename__ = "ai_agent_event"

    run_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("ai_agent_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class AgentApprovalModel(MappedBase):
    """一次写工具调用的预览与人工决定；同一调用只允许一条审批。"""

    __tablename__ = "ai_agent_approval"
    __table_args__ = (UniqueConstraint("run_id", "call_id", name="uq_ai_agent_approval_call"),)

    approval_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("ai_agent_run.run_id", ondelete="CASCADE"), nullable=False
    )
    call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    preview: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    revision: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
