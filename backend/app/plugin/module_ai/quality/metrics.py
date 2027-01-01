"""检索评估纯函数指标（无数据库/配置依赖，供 service 与离线 CLI 共用）。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any


def dedupe_preserve_order(values: Sequence[Any]) -> list[Any]:
    """按首次出现顺序去重。"""
    seen: set[Any] = set()
    output: list[Any] = []
    for item in values:
        if item in seen:
            continue
        seen.add(item)
        output.append(item)
    return output


def compute_ndcg(expected: Sequence[Any], retrieved: Sequence[Any], *, k: int | None = None) -> float:
    """基于二元相关度计算 NDCG@K（对重复命中的相同目标只计首次相关增益）。"""
    expected_set = set(expected)
    if not expected_set:
        return 0.0
    cutoff = len(retrieved) if k is None else max(0, int(k))
    if cutoff == 0:
        return 0.0
    sliced = list(retrieved)[:cutoff]
    seen_relevant: set[Any] = set()
    dcg = 0.0
    for rank, identifier in enumerate(sliced, 1):
        if identifier in expected_set and identifier not in seen_relevant:
            seen_relevant.add(identifier)
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(expected_set), cutoff)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    if idcg <= 0.0:
        return 0.0
    return dcg / idcg


def score_retrieval(expected: list[int], retrieved: list[int]) -> dict[str, float]:
    expected_ids = set(expected)
    matched = expected_ids.intersection(retrieved)
    first_rank = next((rank for rank, identifier in enumerate(retrieved, 1) if identifier in expected_ids), None)
    return {
        "hit_rate": float(bool(matched)),
        "recall": len(matched) / len(expected_ids),
        "mrr": 1 / first_rank if first_rank else 0.0,
    }
