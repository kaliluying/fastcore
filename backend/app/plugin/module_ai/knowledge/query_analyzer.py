"""用于平衡语义检索与精确匹配检索的查询策略。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class QueryAnalysis:
    query_type: str
    suggested_alpha: float
    confidence: float
    features: dict[str, Any]


class QueryAnalyzer:
    """对查询分类，并给出向量检索与 BM25 检索的权重建议。"""

    EXACT_PATTERNS = [
        r"第\s*\d+\s*条",
        r"第\s*[一二三四五六七八九十百千万]+\s*条",
        r"[A-Z]{2,}\s*第?\s*\d+\s*条",
        r"编号[:：]?\s*[A-Z0-9]+",
        r"(?:文档|合同|协议|政策)\s*(?:编号|编码|号)\s*:?\s*\w+",
        r"^\d+$",
        r"[A-Z]{3,}\d+",
    ]
    # 使用 ASCII 边界而非 \b，避免中文字符（在 Python regex 中属于 \w）紧邻技术标识时失效。
    TECHNICAL_EXACT_PATTERNS: list[tuple[str, str]] = [
        (
            "filename",
            r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9][A-Za-z0-9._-]*\.(?:"
            r"py|js|mjs|cjs|ts|tsx|jsx|vue|html|css|scss|less|"
            r"md|mdx|rst|txt|pdf|docx?|xlsx?|pptx?|csv|jsonl?|"
            r"ya?ml|toml|ini|cfg|conf|env|xml|sql|sh|bash|zsh|ps1|bat|"
            r"go|rs|java|kt|swift|cpp?|cc|hpp|h|rb|php|lua|lock|log|"
            r"svg|png|jpe?g|webp|gif|zip|tar|gz"
            r")|\.env(?:\.[A-Za-z0-9_-]+)?)(?![A-Za-z0-9_])",
        ),
        (
            "upper_snake_case",
            r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![A-Za-z0-9_])",
        ),
        (
            "snake_case",
            r"(?<![A-Za-z0-9_])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![A-Za-z0-9_])",
        ),
        (
            "permission_code",
            r"(?<![A-Za-z0-9_:/])[a-z][a-z0-9_]*(?::[a-z0-9_]+){2,}(?![A-Za-z0-9_])",
        ),
        (
            "path",
            r"(?<![A-Za-z0-9_:/])/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.:{}-]+)+(?![A-Za-z0-9_])"
            r"|(?<![A-Za-z0-9_:/.-])[A-Za-z0-9_.-]{2,}(?:/[A-Za-z0-9_.-]{2,}){2,}(?![A-Za-z0-9_])"
            r"|(?<![A-Za-z0-9_:/.-])(?:[A-Za-z0-9_.-]*[_.-][A-Za-z0-9_.-]*)/[A-Za-z0-9_.-]{2,}(?![A-Za-z0-9_])"
            r"|(?<![A-Za-z0-9_:/.-])[A-Za-z0-9_.-]{2,}/(?:[A-Za-z0-9_.-]*[_.-][A-Za-z0-9_.-]*)(?![A-Za-z0-9_])",
        ),
        (
            "backtick_term",
            r"`[^`\s][^`\n]{0,63}`",
        ),
        (
            "kebab_case",
            r"(?<![A-Za-z0-9_])(?:--)?[a-z][a-z0-9]*(?:-[a-z0-9]+)+(?![A-Za-z0-9_])",
        ),
        (
            "rule_code",
            r"(?<![A-Za-z0-9_])[A-Z][0-9]{3,}(?![A-Za-z0-9_])",
        ),
    ]
    SEMANTIC_KEYWORDS = [
        "如何",
        "怎么",
        "怎样",
        "什么是",
        "为什么",
        "是否",
        "能否",
        "方法",
        "流程",
        "步骤",
        "原因",
        "区别",
        "比较",
        "解释",
        "说明",
        "介绍",
        "定义",
        "概念",
    ]
    CITATION_PATTERNS = [r"《[^》]+》", r"「[^」]+」", r"【[^】]+】"]
    _EXACT_MATCH_WEIGHT = 0.45
    _SEMANTIC_ALPHA = 0.7

    def analyze(self, query: str) -> QueryAnalysis:
        normalized = query.strip()
        features: dict[str, Any] = {}
        exact_score = 0.0
        for pattern in self.EXACT_PATTERNS:
            if re.search(pattern, normalized):
                exact_score += self._EXACT_MATCH_WEIGHT
                features[f"exact_pattern_{pattern[:10]}"] = True

        for name, pattern in self.TECHNICAL_EXACT_PATTERNS:
            match = re.search(pattern, normalized)
            if match is None:
                continue
            if name == "path" and not re.search(r"[A-Za-z]", match.group(0)):
                continue
            exact_score += self._EXACT_MATCH_WEIGHT
            features[f"tech_{name}"] = True

        for pattern in self.CITATION_PATTERNS:
            if re.search(pattern, normalized):
                exact_score += 0.2
                features["has_citation"] = True

        semantic_score = 0.0
        for keyword in self.SEMANTIC_KEYWORDS:
            if keyword in normalized:
                semantic_score += 0.2
                features[f"semantic_keyword_{keyword}"] = True

        if len(normalized) > 15 and (re.search(r"[\u4e00-\u9fff]", normalized) or len(normalized.split()) > 2):
            semantic_score += 0.1
            features["long_query"] = True

        total_score = exact_score + semantic_score
        if total_score > 0:
            exact_score /= total_score
            semantic_score /= total_score

        if exact_score > 0.6:
            query_type, suggested_alpha, confidence = "exact", 0.3, exact_score
        elif semantic_score > 0.6:
            query_type, suggested_alpha, confidence = "semantic", self._SEMANTIC_ALPHA, semantic_score
        else:
            query_type, suggested_alpha, confidence = "mixed", 0.5, 0.5

        return QueryAnalysis(query_type, suggested_alpha, confidence, features)

    def adjust_alpha(self, base_alpha: float, query: str) -> float:
        analysis = self.analyze(query)
        if analysis.confidence > 0.7:
            return analysis.suggested_alpha
        return base_alpha * 0.7 + analysis.suggested_alpha * 0.3
