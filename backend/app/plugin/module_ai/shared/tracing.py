"""LangSmith 可观测性辅助工具。

封装父/子 Span 与 LangChain RunnableConfig，满足：
- 默认关闭 tracing 时零客户端初始化、零网络开销；
- 严禁传入 project_name / session_name / 顶层 session_id，避免与
  LANGSMITH_AGENT_ID + LANGSMITH_AGENT_ENVIRONMENT 冲突报 400；
- 自动过滤敏感元数据键，不记录密钥、Token、认证头或隐私凭据。
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import uuid
from collections.abc import AsyncGenerator, Generator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal, cast

import langsmith
from langchain_core.runnables import RunnableConfig
from langsmith import Client
from langsmith import address as langsmith_address
from langsmith.run_helpers import get_current_run_tree, get_tracing_context, tracing_context
from langsmith.run_trees import RunTree
from langsmith.utils import LangSmithConflictError, tracing_is_enabled

from app.core.logger import logger

RunType = Literal["tool", "chain", "llm", "retriever", "embedding", "prompt", "parser"]

LANGSMITH_FEEDBACK_KEY = "user_feedback"
MAX_FEEDBACK_COMMENT_CHARS = 500
LANGSMITH_FEEDBACK_TIMEOUT_SECONDS = 10.0
_LANGSMITH_FEEDBACK_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "fastcore:ai_answer_feedback")
_FEEDBACK_RATING_SCORES: dict[str, float] = {
    "helpful": 1.0,
    "incorrect": 0.0,
}
_BACKGROUND_FEEDBACK_TASKS: set[asyncio.Task[Any]] = set()

_REDACTED = "[REDACTED]"
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
_QUOTED_VALUE_RE = r""""(?:\\[\s\S]|[^"\\])*(?:"|\\?\Z)|'(?:\\[\s\S]|[^'\\])*(?:'|\\?\Z)"""
_URL_CREDENTIALS_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])[a-z][a-z0-9+.-]{0,31}://[^\s/'\"<>]+@[^\s'\"<>]+")
_SENSITIVE_HEADER_RE = re.compile(
    r"""(?im)(["']?(?<![A-Za-z0-9_])(?:authorization|proxy-authorization|cookies?|set-cookie|x-api-key|x-auth-token)["']?\s*[:=]\s*)"""
    + "(?:"
    + _QUOTED_VALUE_RE
    + r"|[^\r\n]+)"
)
_SENSITIVE_KV_RE = re.compile(
    r"""(?i)(["']?(?<![A-Za-z0-9_.-])(?=[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|credential|cookie|session))"""
    r"""[\w.-]+["']?\s*[:=]\s*)""" + "(?:" + _QUOTED_VALUE_RE + r"|[^\s,;}\]]+)"
)
_AUTH_SCHEME_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]+=*")
_JWT_RE = re.compile(r"(?<![A-Za-z0-9_])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?![A-Za-z0-9_])")
_KNOWN_SECRET_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:sk-[A-Za-z0-9_-]{8,}|lsv2_[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|xox[baprs]-[A-Za-z0-9-]+)(?![A-Za-z0-9_])"
)
_EMAIL_RE = re.compile(r"(?i)(?<![A-Z0-9._%+-])[A-Z0-9._%+-]{1,64}@[A-Z0-9.-]{1,253}\.[A-Z]{2,63}(?![A-Za-z0-9_])")
_IP_RE = re.compile(
    r"(?<![A-Za-z0-9_:])\d{1,3}(?:\.\d{1,3}){3}(?![A-Za-z0-9_])|(?<![A-Za-z0-9_:])(?:[0-9a-fA-F]{0,4}:){2,}[0-9a-fA-F:.]*(?:%[\w.-]+)?(?![A-Za-z0-9_])"
)
_CN_PHONE_RE = re.compile(r"(?<![A-Za-z0-9_])(?:\+?86[-\s]?)?1[3-9]\d(?:[-\s]?\d{4}){2}(?![A-Za-z0-9_])")
_INTL_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:\+\d{1,3}[-\s]?(?:\(\d{1,4}\)[-\s]?)?\d{2,4}(?:[-\s]?\d{3,4}){1,3}|\(\d{3,4}\)[-\s]?\d{3,4}[-\s]?\d{4}|0\d{2,3}-\d{7,8})(?![A-Za-z0-9_])"
)

_FORBIDDEN_METADATA_FRAGMENTS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "cookie",
    "credential",
    "private_key",
)
_FORBIDDEN_TOP_LEVEL_KEYS = frozenset({"project_name", "session_name", "session_id"})


@dataclass(frozen=True, slots=True)
class _LlmTraceSpec:
    run_name: str
    tags: tuple[str, ...]
    metadata: dict[str, Any]


_llm_trace_spec: ContextVar[_LlmTraceSpec | None] = ContextVar("ai_llm_trace_spec", default=None)


def sanitize_trace_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    """仅保留安全的基础类型元数据，自动剔除可能包含密钥或隐私头的键。"""
    if not metadata:
        return {}
    safe: dict[str, Any] = {}
    for key, value in metadata.items():
        name = str(key).strip()
        if not name or value is None:
            continue
        lowered = name.lower()
        if lowered in {"project_name", "session_name"}:
            continue
        if any(fragment in lowered for fragment in _FORBIDDEN_METADATA_FRAGMENTS):
            continue
        if isinstance(value, (bool, int, float)):
            safe[name] = value
        elif isinstance(value, str):
            safe[name] = value[:128]
        elif isinstance(value, (list, tuple)) and all(isinstance(item, (str, int, float, bool)) for item in value):
            safe[name] = [item[:64] if isinstance(item, str) else item for item in value[:16]]
    return safe


def _normalize_tags(tags: Sequence[str] | None) -> list[str]:
    if not tags:
        return []
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in tags:
        tag = str(raw).strip()
        if tag and tag not in seen:
            seen.add(tag)
            normalized.append(tag)
    return normalized


def _redact_ip_match(match: re.Match[str]) -> str:
    address = match[0].rstrip(".")
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return match[0]
    return _REDACTED + match[0][len(address) :]


def _redact_phone_match(match: re.Match[str]) -> str:
    raw = match[0]
    digits = sum(ch.isdigit() for ch in raw)
    return _REDACTED if 10 <= digits <= 15 else raw


def sanitize_trace_text(text: str, *, max_length: int = 8_000, collapse_whitespace: bool = False) -> str:
    """脱敏追踪文本中的密钥、凭据 URL、认证头、session、IP、邮箱与手机号，保留日期、普通数字 ID 与排查可读性。"""
    if not text:
        return ""
    cleaned = _PRIVATE_KEY_RE.sub(_REDACTED, text)
    cleaned = _URL_CREDENTIALS_RE.sub(_REDACTED, cleaned)
    cleaned = _SENSITIVE_HEADER_RE.sub(lambda match: match[1] + _REDACTED, cleaned)
    cleaned = _SENSITIVE_KV_RE.sub(lambda match: match[1] + _REDACTED, cleaned)
    cleaned = _AUTH_SCHEME_RE.sub(_REDACTED, cleaned)
    cleaned = _JWT_RE.sub(_REDACTED, cleaned)
    cleaned = _KNOWN_SECRET_TOKEN_RE.sub(_REDACTED, cleaned)
    cleaned = _EMAIL_RE.sub(_REDACTED, cleaned)
    cleaned = _IP_RE.sub(_redact_ip_match, cleaned)
    cleaned = _CN_PHONE_RE.sub(_redact_phone_match, cleaned)
    cleaned = _INTL_PHONE_RE.sub(_redact_phone_match, cleaned)
    if collapse_whitespace:
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_length > 0 and len(cleaned) > max_length:
        if max_length == 1:
            return cleaned[:1]
        return cleaned[: max_length - 1].rstrip() + "…"
    return cleaned


def _redact_trace_value(value: Any, *, depth: int = 0, max_depth: int = 8, max_str: int = 8_000) -> Any:
    """对 LangSmith inputs/outputs 做递归脱敏与体积约束，保留消息角色、工具名与结构可读性。"""
    if depth >= max_depth:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_trace_text(value, max_length=max_str)
    if isinstance(value, Mapping):
        safe: dict[str, Any] = {}
        for key, item in list(value.items())[:64]:
            name = str(key).strip()
            if not name:
                continue
            lowered = name.lower()
            if any(fragment in lowered for fragment in _FORBIDDEN_METADATA_FRAGMENTS):
                safe[name] = _REDACTED
            else:
                safe[name] = _redact_trace_value(item, depth=depth + 1, max_depth=max_depth, max_str=max_str)
        return safe
    if isinstance(value, (list, tuple)):
        return [_redact_trace_value(item, depth=depth + 1, max_depth=max_depth, max_str=max_str) for item in list(value)[:64]]
    return sanitize_trace_text(str(value), max_length=min(max_str, 1_000))


def sanitize_trace_inputs(inputs: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if inputs is None:
        return None
    sanitized = _redact_trace_value(inputs)
    return sanitized if isinstance(sanitized, dict) else {}


def sanitize_trace_outputs(outputs: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if outputs is None:
        return None
    sanitized = _redact_trace_value(outputs)
    return sanitized if isinstance(sanitized, dict) else {}


def _sanitize_trace_extra(extra: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if extra is None:
        return None
    sanitized = dict(extra)
    if isinstance(sanitized.get("metadata"), Mapping):
        # 保留结构化的安全 ID（如 chat_session_id / run_id），同时清洗 metadata 内潜在敏感值。
        sanitized["metadata"] = sanitize_trace_metadata(sanitized["metadata"])
    if isinstance(sanitized.get("invocation_params"), Mapping):
        sanitized["invocation_params"] = _redact_trace_value(sanitized["invocation_params"])
    return sanitized


class _SanitizingTraceClient:
    """LangSmith Client 轻量代理：在回调/上报出口统一脱敏 inputs/outputs/error/extra，保留排查可读性。"""

    def __init__(self, inner: Client) -> None:
        self._inner = inner

    def create_run(self, name: str, inputs: dict[str, Any], run_type: RunType, **kwargs: Any) -> Any:
        safe_inputs = sanitize_trace_inputs(inputs) if isinstance(inputs, Mapping) else {}
        if "outputs" in kwargs and isinstance(kwargs["outputs"], Mapping):
            kwargs["outputs"] = sanitize_trace_outputs(kwargs["outputs"])
        if "error" in kwargs and isinstance(kwargs["error"], str):
            kwargs["error"] = sanitize_trace_text(kwargs["error"], max_length=2_000)
        if "extra" in kwargs and isinstance(kwargs["extra"], Mapping):
            kwargs["extra"] = _sanitize_trace_extra(kwargs["extra"])
        return self._inner.create_run(name, safe_inputs or {}, run_type, **kwargs)

    def update_run(self, run_id: Any, **kwargs: Any) -> Any:
        if "inputs" in kwargs and isinstance(kwargs["inputs"], Mapping):
            kwargs["inputs"] = sanitize_trace_inputs(kwargs["inputs"])
        if "outputs" in kwargs and isinstance(kwargs["outputs"], Mapping):
            kwargs["outputs"] = sanitize_trace_outputs(kwargs["outputs"])
        if "error" in kwargs and isinstance(kwargs["error"], str):
            kwargs["error"] = sanitize_trace_text(kwargs["error"], max_length=2_000)
        if "extra" in kwargs and isinstance(kwargs["extra"], Mapping):
            kwargs["extra"] = _sanitize_trace_extra(kwargs["extra"])
        return self._inner.update_run(run_id, **kwargs)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)


_DEFAULT_SANITIZED_CLIENT: _SanitizingTraceClient | None = None


def _get_sanitizing_trace_client() -> _SanitizingTraceClient:
    """包装当前追踪上下文里的 LangSmith Client；未注入时懒加载默认脱敏客户端。"""
    global _DEFAULT_SANITIZED_CLIENT
    ctx_client = get_tracing_context().get("client")
    if isinstance(ctx_client, _SanitizingTraceClient):
        return ctx_client
    if ctx_client is not None:
        return _SanitizingTraceClient(ctx_client)
    if _DEFAULT_SANITIZED_CLIENT is None:
        _DEFAULT_SANITIZED_CLIENT = _SanitizingTraceClient(
            Client(
                hide_inputs=lambda d: sanitize_trace_inputs(d) or {},
                hide_outputs=lambda d: sanitize_trace_outputs(d) or {},
                hide_metadata=sanitize_trace_metadata,
            )
        )
    return _DEFAULT_SANITIZED_CLIENT


@asynccontextmanager
async def ai_trace(
    name: str,
    run_type: RunType = "chain",
    *,
    inputs: Mapping[str, Any] | None = None,
    tags: Sequence[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> AsyncGenerator[RunTree | None, None]:
    """创建与 Agent Address 兼容的 LangSmith Span；未开启 tracing 时近似零开销。"""
    if not tracing_is_enabled():
        yield None
        return

    safe_inputs = sanitize_trace_inputs(inputs)
    safe_tags = _normalize_tags(tags)
    safe_metadata = sanitize_trace_metadata(metadata)
    sanitized_client = cast(Client, _get_sanitizing_trace_client())
    # 严禁传 project_name / session_name / 顶层 session_id，交由 SDK 按环境变量解析 address。
    with tracing_context(client=sanitized_client):
        async with langsmith.trace(
            name,
            run_type=run_type,
            inputs=safe_inputs,
            tags=safe_tags or None,
            metadata=safe_metadata or None,
            client=sanitized_client,
        ) as run:
            yield run


@contextmanager
def llm_trace_config(
    *,
    run_name: str,
    tags: Sequence[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> Generator[None, None, None]:
    """为作用域内的下一次 LangChain 模型调用设置清晰的 run_name 与 tags，并在出口统一脱敏上报。"""
    if not tracing_is_enabled():
        yield
        return
    sanitized_client = cast(Client, _get_sanitizing_trace_client())
    token = _llm_trace_spec.set(
        _LlmTraceSpec(
            run_name=run_name,
            tags=tuple(_normalize_tags(tags)),
            metadata=sanitize_trace_metadata(metadata),
        )
    )
    try:
        with tracing_context(client=sanitized_client):
            yield
    finally:
        _llm_trace_spec.reset(token)


def build_llm_runnable_config(
    *,
    default_run_name: str,
    default_tags: Sequence[str] = (),
    metadata: Mapping[str, Any] | None = None,
) -> RunnableConfig | None:
    """构造 LangChain RunnableConfig；关闭 tracing 时返回 None。"""
    if not tracing_is_enabled():
        return None
    spec = _llm_trace_spec.get()
    run_name = spec.run_name if spec and spec.run_name else default_run_name
    merged_tags = _normalize_tags([*default_tags, *(spec.tags if spec else ())])
    merged_metadata = sanitize_trace_metadata({**(metadata or {}), **(spec.metadata if spec else {})})
    config: RunnableConfig = {"run_name": run_name}
    if merged_tags:
        config["tags"] = merged_tags
    if merged_metadata:
        config["metadata"] = merged_metadata
    for forbidden in _FORBIDDEN_TOP_LEVEL_KEYS:
        cast(dict[str, Any], config).pop(forbidden, None)
    return config


def normalize_langsmith_run_id(value: Any) -> str | None:
    """校验并规范化 LangSmith Run UUID；非法值或空值返回 None。"""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError):
        return None


def get_current_trace_run_id() -> str | None:
    """获取当前 LangSmith root run 的 UUID 字符串；关闭 tracing 时零副作用返回 None。"""
    if not tracing_is_enabled():
        return None
    run_tree = get_current_run_tree()
    if run_tree is None:
        return None
    raw_id = getattr(run_tree, "trace_id", None) or getattr(run_tree, "id", None)
    return normalize_langsmith_run_id(raw_id)


def build_langsmith_feedback_id(run_id: str, user_id: int | str) -> str:
    """按 (run_id, user_id) 生成确定性 UUID5，确保同一用户反复修改反馈时幂等关联。"""
    normalized_run_id = normalize_langsmith_run_id(run_id)
    if normalized_run_id is None:
        raise ValueError("Invalid LangSmith run_id")
    normalized_user_id = str(user_id).strip()
    return str(uuid.uuid5(_LANGSMITH_FEEDBACK_NAMESPACE, f"{normalized_run_id}:{normalized_user_id}"))


def sanitize_feedback_comment(
    comment: str | None,
    *,
    max_length: int = MAX_FEEDBACK_COMMENT_CHARS,
) -> str | None:
    """清洗并截断反馈备注，移除潜在密钥、凭据 URL、认证头、session、IP、邮箱与手机号。"""
    if not comment:
        return None
    cleaned = str(comment).strip()
    if not cleaned:
        return None
    result = sanitize_trace_text(cleaned, max_length=max_length, collapse_whitespace=True)
    return result or None


def _sync_feedback_blocking(
    *,
    run_id: str,
    feedback_id: str,
    rating: str,
    score: float,
    comment: str | None,
    client: Client | None = None,
) -> bool:
    active_client = client or Client(
        auto_batch_tracing=False,
        disable_prompt_cache=True,
        timeout_ms=(3000, 8000),
    )
    resolved_address = langsmith_address.address_from_env()
    # 严禁传入 project_name / session_name / project_id / session_id，避免与 Agent Address 冲突。
    create_kwargs: dict[str, Any] = {
        "run_id": run_id,
        "key": LANGSMITH_FEEDBACK_KEY,
        "score": score,
        "value": rating,
        "comment": comment,
        "feedback_id": feedback_id,
        "stop_after_attempt": 2,
    }
    if resolved_address is not None:
        create_kwargs["address"] = resolved_address

    try:
        active_client.create_feedback(**create_kwargs)
    except LangSmithConflictError:
        active_client.update_feedback(
            feedback_id,
            score=score,
            value=rating,
            comment=comment,
        )
    return True


async def sync_answer_feedback_to_langsmith(
    *,
    langsmith_run_id: str | None,
    user_id: int | str,
    rating: str,
    comment: str | None = None,
    client: Client | None = None,
) -> bool:
    """尽力而为将用户回答反馈同步到 LangSmith；任何异常仅告警，绝不向外抛出。"""
    if not tracing_is_enabled():
        return False
    normalized_run_id = normalize_langsmith_run_id(langsmith_run_id)
    if normalized_run_id is None:
        return False
    score = _FEEDBACK_RATING_SCORES.get(rating)
    if score is None:
        logger.warning("忽略未知的回答反馈评分类型: rating={}", rating)
        return False

    feedback_id = build_langsmith_feedback_id(normalized_run_id, user_id)
    safe_comment = sanitize_feedback_comment(comment)
    active_client = client if client is not None else get_tracing_context().get("client")
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                _sync_feedback_blocking,
                run_id=normalized_run_id,
                feedback_id=feedback_id,
                rating=rating,
                score=score,
                comment=safe_comment,
                client=active_client,
            ),
            timeout=LANGSMITH_FEEDBACK_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning(
            "同步回答反馈到 LangSmith 失败（已忽略，不影响本地反馈）: run_id={} error_type={}",
            normalized_run_id,
            type(exc).__name__,
        )
        return False


def schedule_answer_feedback_sync(
    *,
    langsmith_run_id: str | None,
    user_id: int | str,
    rating: str,
    comment: str | None = None,
) -> asyncio.Task[bool] | None:
    """非阻塞调度 LangSmith 反馈同步任务；未开启 tracing 或无合法 run_id 时不创建任务。"""
    try:
        if not tracing_is_enabled():
            return None
        normalized_run_id = normalize_langsmith_run_id(langsmith_run_id)
        if normalized_run_id is None:
            return None
        if rating not in _FEEDBACK_RATING_SCORES:
            logger.warning("忽略未知的回答反馈评分类型: rating={}", rating)
            return None
        active_client = get_tracing_context().get("client")
        task = asyncio.create_task(
            sync_answer_feedback_to_langsmith(
                langsmith_run_id=normalized_run_id,
                user_id=user_id,
                rating=rating,
                comment=comment,
                client=active_client,
            )
        )
    except Exception as exc:
        logger.warning(
            "调度 LangSmith 反馈同步任务失败（已忽略，不影响本地反馈）: error_type={}",
            type(exc).__name__,
        )
        return None
    _BACKGROUND_FEEDBACK_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_FEEDBACK_TASKS.discard)
    return task


async def wait_for_feedback_sync_tasks() -> None:
    """等待当前进程内已调度的后台反馈同步任务完成（供优雅收尾或测试使用）。"""
    pending = list(_BACKGROUND_FEEDBACK_TASKS)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
