"""向后兼容导出与模块别名：实际实现位于 app.plugin.module_ai.shared.runtime_logs。"""

import sys

from app.plugin.module_ai.shared import runtime_logs as _shared
from app.plugin.module_ai.shared.runtime_logs import (
    MAX_MATCHED_BYTES,
    MAX_MATCHED_ENTRIES,
    MAX_QUERY_MINUTES,
    MAX_RECORD_BYTES,
    MAX_SCAN_BYTES,
    MAX_SCAN_FILES,
    RUNTIME_LOG_TOOL,
    LogLevel,
    RuntimeLogQuerySchema,
    query_runtime_logs,
    redact_log_text,
)

__all__ = [
    "LogLevel",
    "MAX_MATCHED_BYTES",
    "MAX_MATCHED_ENTRIES",
    "MAX_QUERY_MINUTES",
    "MAX_RECORD_BYTES",
    "MAX_SCAN_BYTES",
    "MAX_SCAN_FILES",
    "RUNTIME_LOG_TOOL",
    "RuntimeLogQuerySchema",
    "query_runtime_logs",
    "redact_log_text",
]

sys.modules[__name__] = _shared
