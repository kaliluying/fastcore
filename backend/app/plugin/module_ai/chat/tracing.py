"""向后兼容导出与模块别名：实际实现位于 app.plugin.module_ai.shared.tracing。"""

import sys

from app.plugin.module_ai.shared import tracing as _shared
from app.plugin.module_ai.shared.tracing import (
    LANGSMITH_FEEDBACK_KEY,
    LANGSMITH_FEEDBACK_TIMEOUT_SECONDS,
    MAX_FEEDBACK_COMMENT_CHARS,
    RunType,
    ai_trace,
    build_langsmith_feedback_id,
    build_llm_runnable_config,
    get_current_trace_run_id,
    llm_trace_config,
    normalize_langsmith_run_id,
    sanitize_feedback_comment,
    sanitize_trace_metadata,
    schedule_answer_feedback_sync,
    sync_answer_feedback_to_langsmith,
    wait_for_feedback_sync_tasks,
)

__all__ = [
    "LANGSMITH_FEEDBACK_KEY",
    "LANGSMITH_FEEDBACK_TIMEOUT_SECONDS",
    "MAX_FEEDBACK_COMMENT_CHARS",
    "RunType",
    "ai_trace",
    "build_langsmith_feedback_id",
    "build_llm_runnable_config",
    "get_current_trace_run_id",
    "llm_trace_config",
    "normalize_langsmith_run_id",
    "sanitize_feedback_comment",
    "sanitize_trace_metadata",
    "schedule_answer_feedback_sync",
    "sync_answer_feedback_to_langsmith",
    "wait_for_feedback_sync_tasks",
]

sys.modules[__name__] = _shared
