"""Runtime log intent routing, attachment citation building, and action parsing."""

from __future__ import annotations

import json
import re
from typing import Any

from . import rag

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
    1. 显式传入 use_runtime_logs / log_query 时始终启用，由下游统一校验权限；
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


def parse_action_from_response(response_text: str) -> dict[str, Any] | None:
    """Parse navigation intents from free-form assistant text."""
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


def extract_action(response_text: str) -> dict[str, Any] | None:
    """Extract structured JSON action payloads or fallback navigation intents."""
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
    return parse_action_from_response(response_text)
