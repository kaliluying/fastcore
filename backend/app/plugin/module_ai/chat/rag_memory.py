"""Memory relevance filtering, preference detection, and user profile extraction."""

from __future__ import annotations

import re
from typing import Any

from .rag_retriever import (
    _KEYWORD_STOPWORDS,
    MAX_INJECTED_MEMORIES,
    MAX_MEMORY_CHARS,
    MAX_MEMORY_ITEM_CHARS,
    MAX_UNIVERSAL_PREFERENCE_MEMORIES,
    KeywordKnowledgeRetriever,
    _clip,
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")


def _sanitize_memory_text(value: Any, limit: int) -> str:
    """与 agent.public._sanitize_untrusted_text 对齐清洗与截断，确保筛选预算与注入长度一致。"""
    text = _CONTROL_CHARS_RE.sub(" ", str(value or ""))
    text = text.replace("【", "(").replace("】", ")").replace("《", "(").replace("》", ")")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return _clip(text, limit)

# 跨话题显式偏好 / 回答风格类记忆键（即使 memory_type 缺省为 fact 也可识别为通用风格偏好）
_UNIVERSAL_PREFERENCE_KEYS = frozenset(
    {
        "回答风格",
        "回答语言与风格",
        "回复风格",
        "输出风格",
        "输出格式",
        "语言风格",
        "语言偏好",
        "沟通风格",
        "表达风格",
        "回答偏好",
        "回复偏好",
        "回答要求",
        "回复要求",
        "输出要求",
        "语言要求",
        "用户偏好",
        "偏好",
        "style",
        "response_style",
        "answer_style",
        "preference",
        "language",
    }
)

# 通用回答/表达偏好语义特征（用于区分通用偏好与仅记录具体页面路径的条目）
_UNIVERSAL_STYLE_VALUE_RE = re.compile(
    r"(?:简洁|简短|精简|言简意赅|直接给结论|先给结论|结论先行|分点|列表|表格|要点|步骤|"
    r"中文|英文|英语|双语|口语|通俗|专业|正式|幽默|温和|严谨|详细|展开|"
    r"回答|回复|输出|解释|说明|表述|语气|格式|风格|代码示例|附来源|引用来源|不要编造|别编造|不废话|"
    r"以后|今后|始终|每次|默认|一律|"
    r"\b(?:concise|brief|short|bullet|list|table|chinese|english|bilingual|step[\s-]?by[\s-]?step|"
    r"formal|casual|code\s+example|cite|citation|always|reply|respond|answer|output|format|tone|style)\b)",
    re.IGNORECASE,
)

# 跨话题全局工作规则（仅召回约束 AI 普遍回答行为的规则，具体领域业务规则仍按相关性召回）
_GLOBAL_WORK_RULE_RE = re.compile(
    r"(?:所有|每次|始终|一律|必须|禁止|不得|不要).{0,8}(?:回答|回复|建议|输出|结论|引用|来源|编造|猜测|中文|英文|格式)|"
    r"(?:回答|回复|建议|输出).{0,8}(?:必须|始终|一律|引用来源|附来源|简短|简洁|用中文|分点|列表)|"
    r"\b(?:all\s+(?:answers?|replies|responses|suggestions)|always\s+(?:cite|respond|reply|answer|use))\b",
    re.IGNORECASE,
)

# 记忆相关性匹配中的高频泛化词：问题含明确领域词时，单独命中这类泛化词不应拉入无关记忆
_MEMORY_WEAK_TOKENS = frozenset(
    {
        "系统",
        "管理",
        "平台",
        "后台",
        "模块",
        "设置",
        "配置",
        "路径",
        "路由",
        "数据",
        "记录",
        "方式",
        "方法",
        "流程",
        "说明",
        "备注",
        "默认",
        "常用",
        "查找",
        "查询",
        "搜索",
        "获取",
        "添加",
        "新增",
        "创建",
        "编辑",
        "修改",
        "删除",
        "更新",
        "处理",
        "执行",
        "维护",
        "支持",
        "相关",
        "使用",
        "问题",
        "system",
        "admin",
        "page",
        "config",
        "manage",
        "data",
        "note",
    }
)

# 用户询问自身职责/身份/项目背景时的语义键映射（如“我负责什么”→ 职责/工作职责）
_SELF_INQUIRY_RULES: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = (
    (
        re.compile(
            r"(?:我(?:主要)?负责|我的?(?:工作)?职责|我的?岗位|我做什么工作|\bmy\s+(?:job|role|responsibilit))",
            re.IGNORECASE,
        ),
        frozenset({"职责", "工作职责", "岗位", "角色", "用户身份", "job", "role"}),
    ),
    (
        re.compile(
            r"(?:我是谁|我叫什么|我的?(?:名字|姓名|身份)|\b(?:who\s+am\s+i|my\s+name|my\s+identity)\b)",
            re.IGNORECASE,
        ),
        frozenset({"用户身份", "用户姓名", "姓名", "身份", "职责", "工作职责", "job", "name"}),
    ),
    (
        re.compile(
            r"(?:我在哪(?:里|儿)?(?:工作|办公|住)?|我的?(?:所在地|城市|地址)|\bwhere\s+(?:am\s+i|do\s+i\s+live)\b)",
            re.IGNORECASE,
        ),
        frozenset({"用户所在地", "所在地", "城市", "location"}),
    ),
    (
        re.compile(
            r"(?:我们(?:的)?项目|我的?项目|技术栈|用什么(?:技术|框架|语言)|\b(?:our|my)\s+(?:project|stack|tech)\b)",
            re.IGNORECASE,
        ),
        frozenset({"项目背景", "技术栈", "项目", "project", "tech_stack", "stack"}),
    ),
    (
        re.compile(
            r"(?:你记得我|关于我的?(?:记忆|信息|偏好|资料)|我的?偏好|\bwhat\s+do\s+you\s+(?:remember|know)\s+about\s+me\b)",
            re.IGNORECASE,
        ),
        frozenset(
            {
                "用户身份",
                "用户姓名",
                "用户所在地",
                "工作职责",
                "职责",
                "项目背景",
                "技术栈",
                "回答风格",
                "回答语言与风格",
                "偏好",
                "业务规则",
                "style",
                "job",
            }
        ),
    ),
)


def _format_memory_line(memory: dict[str, Any], *, max_item_chars: int = MAX_MEMORY_ITEM_CHARS) -> str:
    key = _sanitize_memory_text(memory.get("key"), 256)
    value = _sanitize_memory_text(memory.get("value"), max_item_chars)
    return f"- {key}: {value}\n"


def _memory_priority(memory: dict[str, Any]) -> int:
    raw = memory.get("priority")
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        return int(raw)
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return 0


def _is_universal_preference_memory(memory: dict[str, Any]) -> bool:
    """判断记忆是否属于真正影响回答方式/工作规范的跨话题通用偏好或全局规则。"""
    key = str(memory.get("key") or "").strip()
    value = str(memory.get("value") or "").strip()
    if not key and not value:
        return False

    memory_type = str(memory.get("memory_type") or "").strip().lower()
    key_lower = key.lower()
    combined = f"{key} {value}"
    has_route = bool(KeywordKnowledgeRetriever._extract_route_paths(combined))
    if has_route:
        return False
    has_style_cue = bool(_UNIVERSAL_STYLE_VALUE_RE.search(combined))

    if memory_type == "user_preference":
        # 仅将具备回答风格/格式/语言/沟通行为特征的偏好作为跨话题通用偏好（排除生活喜好如“喜欢喝咖啡”）。
        return has_style_cue
    if key_lower in _UNIVERSAL_PREFERENCE_KEYS:
        return has_style_cue
    if memory_type == "work_rule":
        return bool(_GLOBAL_WORK_RULE_RE.search(combined))
    return False


def _extract_self_inquiry_keys(query: str) -> frozenset[str]:
    matched_keys: set[str] = set()
    for pattern, keys in _SELF_INQUIRY_RULES:
        if pattern.search(query):
            matched_keys.update(keys)
    return frozenset(matched_keys)


def _score_memory_relevance(
    *,
    query: str,
    query_tokens: set[str],
    query_routes: set[str],
    self_inquiry_keys: frozenset[str],
    memory: dict[str, Any],
) -> int:
    key = str(memory.get("key") or "").strip()
    category = str(memory.get("category") or "").strip()
    value = str(memory.get("value") or "").strip()
    if not key and not value:
        return 0

    key_text = f"{key} {category}".strip()
    searchable = f"{key_text} {value}".lower()

    key_tokens = KeywordKnowledgeRetriever._tokenize(key_text)
    value_tokens = KeywordKnowledgeRetriever._tokenize(value)
    mem_tokens = key_tokens | value_tokens
    mem_routes = KeywordKnowledgeRetriever._extract_route_paths(searchable)

    matched_routes = query_routes & mem_routes
    self_hint_matched = bool(self_inquiry_keys) and (
        key.lower() in self_inquiry_keys or bool(key_tokens & self_inquiry_keys)
    )

    matched_tokens = query_tokens & mem_tokens
    query_specific = query_tokens - _MEMORY_WEAK_TOKENS
    matched_specific = matched_tokens - _MEMORY_WEAK_TOKENS
    matched_weak = matched_tokens & _MEMORY_WEAK_TOKENS

    if not matched_routes and not self_hint_matched and not matched_specific:
        if query_specific:
            return 0
        if len(matched_weak) < 2 and not (matched_weak & key_tokens):
            return 0

    score = len(matched_routes) * 16
    if self_hint_matched:
        score += 10
    for token in matched_specific:
        score += 6 if token in key_tokens else 3
    for token in matched_weak:
        score += 2 if token in key_tokens else 1

    stripped_query = query.strip().lower()
    if (
        len(stripped_query) >= 2
        and stripped_query not in _KEYWORD_STOPWORDS
        and stripped_query not in _MEMORY_WEAK_TOKENS
        and stripped_query in searchable
    ):
        score += 4

    return score


def select_relevant_memories(
    query: str,
    memories: list[dict[str, Any]] | None,
    *,
    max_items: int = MAX_INJECTED_MEMORIES,
    max_universal_items: int = MAX_UNIVERSAL_PREFERENCE_MEMORIES,
    max_chars: int = MAX_MEMORY_CHARS,
    max_item_chars: int = MAX_MEMORY_ITEM_CHARS,
) -> list[dict[str, Any]]:
    """按当前提问相关性筛选并排序长期记忆，同时保留跨话题的通用回答偏好。"""
    if not memories or max_items <= 0 or max_chars <= 0:
        return []

    query_text = (query or "").strip()
    query_tokens = KeywordKnowledgeRetriever._tokenize(query_text)
    query_routes = KeywordKnowledgeRetriever._extract_route_paths(query_text)
    self_inquiry_keys = _extract_self_inquiry_keys(query_text)

    relevant: list[tuple[int, int, int, dict[str, Any]]] = []
    universal: list[tuple[int, int, dict[str, Any]]] = []

    for index, memory in enumerate(memories):
        if not isinstance(memory, dict):
            continue
        score = _score_memory_relevance(
            query=query_text,
            query_tokens=query_tokens,
            query_routes=query_routes,
            self_inquiry_keys=self_inquiry_keys,
            memory=memory,
        )
        priority = _memory_priority(memory)
        if score > 0:
            relevant.append((score, priority, index, memory))
        elif _is_universal_preference_memory(memory):
            universal.append((priority, index, memory))

    relevant.sort(key=lambda item: (-item[0], -item[1], item[2]))
    universal.sort(key=lambda item: (-item[0], item[1]))

    # 相关记忆不足时允许通用偏好合理利用剩余槽位，避免白白空置。
    selected_relevant_initial = [item[3] for item in relevant[:max_items]]
    reserved_universal = min(len(universal), max_universal_items, max_items)
    relevant_cap = max(0, max_items - reserved_universal)
    selected_relevant = selected_relevant_initial[:relevant_cap]
    universal_cap = min(max_items - len(selected_relevant), max_items)
    selected_universal = [item[2] for item in universal[:universal_cap]]

    ordered = [*selected_relevant, *selected_universal]
    selected: list[dict[str, Any]] = []
    used_chars = 0
    for memory in ordered:
        # 按注入端的单条截断与清洗后口径计费，避免超长单条虚假占满预算。
        line_len = len(_format_memory_line(memory, max_item_chars=max_item_chars))
        if used_chars + line_len > max_chars:
            continue
        selected.append(memory)
        used_chars += line_len
    return selected


def _extract_user_profile(user: Any | None) -> dict[str, Any]:
    if user is None:
        return {}
    return {
        field_name: value
        for field_name in ("name", "description")
        if (value := getattr(user, field_name, None)) not in (None, "")
    }
