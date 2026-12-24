"""向后兼容导出与模块别名：实际实现位于 app.plugin.module_ai.shared.usage。"""

import sys

from app.plugin.module_ai.shared import usage as _shared
from app.plugin.module_ai.shared.usage import (
    finish_call,
    provider_call,
    provider_tokens,
    reserve_call,
    set_quota,
    track_chat_usage,
    track_stream_usage,
    usage_context,
    usage_day,
    usage_summary,
)

__all__ = [
    "finish_call",
    "provider_call",
    "provider_tokens",
    "reserve_call",
    "set_quota",
    "track_chat_usage",
    "track_stream_usage",
    "usage_context",
    "usage_day",
    "usage_summary",
]

sys.modules[__name__] = _shared
