"""向后兼容导出与模块别名：实际实现位于 app.plugin.module_ai.shared.usage_model。"""

import sys

from app.plugin.module_ai.shared import usage_model as _shared
from app.plugin.module_ai.shared.usage_model import AiUsageDailyModel, AiUsageQuotaModel, AiUsageRecordModel

__all__ = ["AiUsageDailyModel", "AiUsageQuotaModel", "AiUsageRecordModel"]

sys.modules[__name__] = _shared
