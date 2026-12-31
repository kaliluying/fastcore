"""多轮对话查询指代消解器（轻量、确定性、零额外模型成本）。

仅在检测到明显的指代、省略或追问信号时，从最近的用户提问中提取主题词
拼接到检索 query 前；独立完整的新问题原样返回，避免历史主题污染新查询。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .jieba_analyzer import cut_chinese_tokens

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_PUNCT_RE = re.compile(r"[？?！!。.,，;；:：、…\s]+$")
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._:/-]{1,}")
_NUMERIC_TOKEN_RE = re.compile(r"\b\d{3,}\b")
_ZH_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,}")

# 中文显式指代词/上文回指词（避免“其它”、“同一个事务”等误触发）
_ZH_IT_ANAPHORA_RE = re.compile(r"它们|(?<!其)它")
_ZH_ANAPHORA_MARKERS = (
    "这个",
    "那个",
    "这些",
    "那些",
    "该方案",
    "该配置",
    "该参数",
    "该模块",
    "该接口",
    "该功能",
    "该文档",
    "该服务",
    "该策略",
    "该命令",
    "此方案",
    "此配置",
    "上述",
    "上面",
    "前面",
    "刚才",
    "上文",
    "上一个",
    "前一个",
    "同样",
)

# 中文无条件追问/省略短语（无论长度都视为追问）
_ZH_CONTINUATION_PHRASES = (
    "还有呢",
    "还有什么",
    "还有吗",
    "补充一下",
    "再补充",
    "继续说",
    "接着说",
    "详细说说",
    "详细介绍",
    "展开说说",
    "具体步骤",
    "默认值是多少",
    "区别呢",
    "有什么区别",
    "对比一下",
    "举例说明",
    "有例子吗",
    "举个例子",
    "然后呢",
    "下一步",
    "接下来",
    "那怎么",
    "那如果",
    "能再说",
)

# 中文需要结合“无独立实体/短问句”判断的动作型省略短语
_ZH_ELLIPSIS_ACTION_PHRASES = (
    "具体怎么",
    "怎么配置",
    "怎么设置",
    "怎么用",
    "如何使用",
    "怎么开启",
    "怎么关闭",
    "怎么重置",
    "怎么排查",
    "怎么解决",
    "报错怎么办",
    "默认值",
    "参数是什么",
    "区别是什么",
)

# 英文显式指代词/上文回指词（排除定语从句连接词 that 与形式主语 it 等独立问句）
_EN_ANAPHORA_RE = re.compile(
    r"\b(?:they|them|their|these|those|its|previous|former|earlier)\b"
    r"|\b(?:the|this|that)\s+above\b"
    r"|\bthe\s+same\b"
    r"|\b(?:configure|reset|enable|disable|use|install|deploy|fix|run|debug|update|delete|remove|restart|check|explain|describe|about|for|of|with|on|in|from)\s+it\b"
    r"|^(?:it|is\s+it|does\s+it|can\s+it|should\s+it|how\s+does\s+it|how\s+is\s+it|what\s+does\s+it)\b"
    r"|^(?:what|how|why|can|does|is|will)\s+(?:this|that)\b"
    r"|^(?:this|that)\s+(?:one|option|setting|feature|config|parameter|error|command|api|endpoint|step)\b",
    re.IGNORECASE,
)

# 英文常见省略追问短语
_EN_FOLLOWUP_RE = re.compile(
    r"\b(?:more\s+details|tell\s+me\s+more|what\s+else|anything\s+else|how\s+about|and\s+then|"
    r"continue|default\s+value|how\s+to\s+configure|how\s+to\s+reset|how\s+to\s+enable|"
    r"how\s+to\s+disable|what\s+are\s+the\s+steps|give\s+an\s+example|any\s+examples)\b",
    re.IGNORECASE,
)

# 提取主题词时过滤的停用词、虚词、疑问词与指代词
_STOPWORDS = frozenset(
    {
        # 中文
        "什么",
        "怎么",
        "怎样",
        "如何",
        "为什么",
        "为何",
        "哪些",
        "哪个",
        "哪里",
        "在哪",
        "多少",
        "几",
        "是否",
        "能否",
        "可以",
        "能不能",
        "应该",
        "需要",
        "想要",
        "请问",
        "帮我",
        "帮忙",
        "麻烦",
        "告诉",
        "一下",
        "一个",
        "一些",
        "这个",
        "那个",
        "这些",
        "那些",
        "它们",
        "自己",
        "我们",
        "你们",
        "他们",
        "以及",
        "因为",
        "所以",
        "但是",
        "如果",
        "或者",
        "还有",
        "补充",
        "继续",
        "详细",
        "具体",
        "刚才",
        "上面",
        "前面",
        "上述",
        "默认",
        "配置",
        "设置",
        "使用",
        "方法",
        "步骤",
        "问题",
        "时候",
        "介绍",
        "说明",
        "解释",
        "查看",
        "了解",
        "关于",
        "通过",
        "进行",
        "没有",
        "不是",
        "就是",
        "是不是",
        "意思",
        "区别",
        "对比",
        "例子",
        "现在",
        "目前",
        "这样",
        "那样",
        "这里",
        "那里",
        # 英文
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "about",
        "that",
        "this",
        "these",
        "those",
        "they",
        "them",
        "their",
        "your",
        "our",
        "its",
        "how",
        "what",
        "why",
        "when",
        "where",
        "who",
        "which",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "have",
        "has",
        "had",
        "been",
        "being",
        "are",
        "was",
        "were",
        "not",
        "but",
        "all",
        "any",
        "more",
        "most",
        "some",
        "details",
        "please",
        "show",
        "tell",
        "explain",
        "give",
        "know",
        "use",
        "using",
        "above",
        "same",
        "previous",
        "earlier",
        "default",
        "value",
        "values",
        "steps",
        "config",
        "configure",
        "setting",
        "settings",
        "reset",
        "else",
        "continue",
        "example",
        "examples",
    }
)

_ALLOWED_USER_ROLES = frozenset({"user", "human"})
_MAX_TOPIC_TERMS = 6


@dataclass(frozen=True, slots=True)
class QueryRewriteResult:
    """多轮查询改写结果。"""

    original_query: str
    rewritten_query: str
    applied: bool
    reason: str


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", value)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _extract_user_history(
    history: Sequence[tuple[str, str]] | Sequence[str],
    *,
    current_query: str,
    max_history_turns: int,
) -> list[str]:
    """仅提取最近的用户提问，严禁混入助手长回复或系统提示。"""
    if max_history_turns <= 0 or not history:
        return []
    current_key = current_query.casefold()
    collected: list[str] = []
    for item in history:
        if isinstance(item, str):
            text = _clean_text(item)
        elif isinstance(item, tuple) and len(item) >= 2:
            role = _clean_text(str(item[0])).lower()
            if role not in _ALLOWED_USER_ROLES:
                continue
            text = _clean_text(str(item[1]))
        else:
            continue
        if not text or text.casefold() == current_key:
            continue
        collected.append(text)
    return collected[-max_history_turns:]


def _detect_followup_reason(query: str) -> str | None:
    """检测查询是否包含明显的指代、省略或追问信号。"""
    if _ZH_IT_ANAPHORA_RE.search(query):
        return "zh_anaphora"
    for marker in _ZH_ANAPHORA_MARKERS:
        if marker in query:
            return "zh_anaphora"
    if _EN_ANAPHORA_RE.search(query):
        return "en_anaphora"
    for phrase in _ZH_CONTINUATION_PHRASES:
        if phrase in query:
            return "zh_followup_phrase"
    if _EN_FOLLOWUP_RE.search(query):
        return "en_followup_phrase"

    stripped = _TRAILING_PUNCT_RE.sub("", query)
    has_standalone_entity = bool(_ASCII_TOKEN_RE.search(stripped) or _NUMERIC_TOKEN_RE.search(stripped))
    if not has_standalone_entity and len(stripped) <= 10:
        for phrase in _ZH_ELLIPSIS_ACTION_PHRASES:
            if stripped == phrase or stripped.startswith(phrase):
                return "zh_ellipsis_action"
        # 仅对无独立实体且以追问语气词结尾的极短片段（如 "呢"、"然后吗"）触发
        if len(stripped) <= 4 and stripped.endswith(("呢", "吗", "嘛")):
            return "short_ellipsis"
    return None


def _tokenize_safe(text: str) -> list[str]:
    """优先复用 jieba 分词；不可用时退化为安全正则分词。"""
    tokens: list[str] = []
    try:
        tokens.extend(cut_chinese_tokens(text))
    except Exception:
        tokens.extend(_ZH_WORD_RE.findall(text))
        tokens.extend(_ASCII_TOKEN_RE.findall(text))
        tokens.extend(_NUMERIC_TOKEN_RE.findall(text))
    return tokens


def _extract_topic_terms(user_queries: list[str], *, current_query: str) -> list[str]:
    """从最近相关用户提问（倒序优先）提取去重后的核心主题词。"""
    existing_lower = {tok.casefold() for tok in _tokenize_safe(current_query)}
    current_lower = current_query.casefold()
    terms: list[str] = []
    seen: set[str] = set()

    for turn in reversed(user_queries):
        for raw in _tokenize_safe(turn):
            token = _clean_text(raw).strip(".,;:!?()[]{}'\"`“”‘’。，；：！？、（）【】《》")
            if not token:
                continue
            low = token.casefold()
            if low in seen or low in _STOPWORDS or low in existing_lower:
                continue
            if low in current_lower and len(low) >= 2:
                continue
            is_ascii = bool(_ASCII_TOKEN_RE.fullmatch(token))
            is_num = bool(_NUMERIC_TOKEN_RE.fullmatch(token))
            is_zh = len(token) >= 2 and all("\u4e00" <= ch <= "\u9fff" for ch in token)
            if not (is_ascii or is_num or is_zh):
                continue
            seen.add(low)
            terms.append(token)
            if len(terms) >= _MAX_TOPIC_TERMS:
                return terms
    return terms


def rewrite_followup_query(
    query: str,
    history: Sequence[tuple[str, str]] | Sequence[str],
    *,
    max_history_turns: int = 3,
    max_output_chars: int = 500,
) -> QueryRewriteResult:
    """对存在明显指代/省略/追问信号的多轮查询进行轻量检索增强。

    Args:
        query: 当前用户查询。
        history: 历史消息序列；支持 ``(role, content)`` 元组（仅采纳 user/human 角色）
            或纯用户提问字符串序列。
        max_history_turns: 最多回顾的最近用户提问轮数。
        max_output_chars: 改写后输出字符串的最大字符数上限。

    Returns:
        QueryRewriteResult，包含原查询、改写后查询、是否应用及判定原因。
    """
    cleaned_query = _clean_text(query)
    if not cleaned_query:
        return QueryRewriteResult(
            original_query="",
            rewritten_query="",
            applied=False,
            reason="empty_query",
        )

    user_history = _extract_user_history(
        history,
        current_query=cleaned_query,
        max_history_turns=max_history_turns,
    )
    if not user_history:
        return QueryRewriteResult(
            original_query=cleaned_query,
            rewritten_query=cleaned_query,
            applied=False,
            reason="no_history",
        )

    reason = _detect_followup_reason(cleaned_query)
    if reason is None:
        return QueryRewriteResult(
            original_query=cleaned_query,
            rewritten_query=cleaned_query,
            applied=False,
            reason="standalone_query",
        )

    topic_terms = _extract_topic_terms(user_history, current_query=cleaned_query)
    if not topic_terms:
        return QueryRewriteResult(
            original_query=cleaned_query,
            rewritten_query=cleaned_query,
            applied=False,
            reason="no_topic_extracted",
        )

    if max_output_chars <= 0 or len(cleaned_query) >= max_output_chars:
        return QueryRewriteResult(
            original_query=cleaned_query,
            rewritten_query=cleaned_query,
            applied=False,
            reason="query_at_limit",
        )

    budget = max_output_chars - len(cleaned_query) - 1
    chosen_terms: list[str] = []
    used = 0
    for term in topic_terms:
        needed = len(term) if not chosen_terms else len(term) + 1
        if used + needed > budget:
            break
        chosen_terms.append(term)
        used += needed

    if not chosen_terms:
        return QueryRewriteResult(
            original_query=cleaned_query,
            rewritten_query=cleaned_query,
            applied=False,
            reason="query_at_limit",
        )

    prefix = " ".join(chosen_terms)
    rewritten = _clean_text(f"{prefix} {cleaned_query}")
    return QueryRewriteResult(
        original_query=cleaned_query,
        rewritten_query=rewritten,
        applied=True,
        reason=reason,
    )
