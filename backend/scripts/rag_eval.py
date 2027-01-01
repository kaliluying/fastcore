#!/usr/bin/env python3
"""RAG 多模式离线对比评测 CLI（仅只读检索，复用 quality 指标计算）。

使用示例（在 backend/ 目录下运行）：
  uv run python scripts/rag_eval.py \
    --dataset tests/fixtures/rag_eval_sample.json \
    --dry-run \
    --modes vector,bm25,hybrid \
    --alphas 0.3,0.5,0.7 \
    --with-rerank \
    --output-md /tmp/rag_eval.md \
    --output-json /tmp/rag_eval.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Any, Literal

# 遵循 AGENTS.md：在导入 app 配置前先设置 ENVIRONMENT。
os.environ.setdefault("ENVIRONMENT", os.getenv("FASTCORE_ENV", "dev"))

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.plugin.module_ai.quality.metrics import compute_ndcg, dedupe_preserve_order, score_retrieval  # noqa: E402

if TYPE_CHECKING:
    from app.plugin.module_ai.knowledge.retrieval import (
        KnowledgeRetriever,
        KnowledgeSearchResult,
    )

ModeName = Literal["vector", "bm25", "hybrid"]
RetrieverFactory = Callable[["EvalModeSpec", int], Any]


@dataclass(slots=True, frozen=True)
class EvalCase:
    id: str
    query: str
    expected_document_ids: list[int] = field(default_factory=list)
    expected_chunk_ids: list[str] = field(default_factory=list)
    expected_keywords: list[str] = field(default_factory=list)
    category: str = "default"


@dataclass(slots=True, frozen=True)
class EvalModeSpec:
    label: str
    mode: ModeName
    alpha: float
    use_rerank: bool = False


def load_eval_dataset(path: str | Path) -> list[EvalCase]:
    """加载 JSON 或 JSONL 评测集文件。"""
    dataset_path = Path(path)
    raw_text = dataset_path.read_text(encoding="utf-8").strip()
    if not raw_text:
        raise ValueError(f"评测集为空: {dataset_path}")

    if dataset_path.suffix.lower() == ".jsonl":
        items = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    else:
        parsed = json.loads(raw_text)
        if isinstance(parsed, dict) and isinstance(parsed.get("cases"), list):
            items = parsed["cases"]
        elif isinstance(parsed, list):
            items = parsed
        else:
            raise ValueError("JSON 评测集必须是数组或包含 cases 数组的对象")

    cases: list[EvalCase] = []
    for index, raw in enumerate(items, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"评测集第 {index} 项不是对象")
        query = str(raw.get("query") or "").strip()
        if not query:
            raise ValueError(f"评测集第 {index} 项缺少 query")
        case_id = str(raw.get("id") or f"case-{index}").strip()
        expected_docs = [int(v) for v in (raw.get("expected_document_ids") or [])]
        expected_chunks = [str(v) for v in (raw.get("expected_chunk_ids") or [])]
        expected_keywords = [str(v).strip() for v in (raw.get("expected_keywords") or []) if str(v).strip()]
        if not expected_docs and not expected_chunks and not expected_keywords:
            raise ValueError(f"评测集用例 {case_id} 至少需要 expected_document_ids/chunk_ids/keywords 之一")
        category = str(raw.get("category") or "default").strip() or "default"
        cases.append(
            EvalCase(
                id=case_id,
                query=query,
                expected_document_ids=dedupe_preserve_order(expected_docs),
                expected_chunk_ids=dedupe_preserve_order(expected_chunks),
                expected_keywords=dedupe_preserve_order(expected_keywords),
                category=category,
            )
        )
    return cases


def build_mode_specs(
    *,
    modes: Sequence[str],
    alphas: Sequence[float],
    with_rerank: bool = False,
) -> list[EvalModeSpec]:
    """根据 CLI 参数生成横向对比配置列表。"""
    specs: list[EvalModeSpec] = []
    for raw_mode in modes:
        mode = raw_mode.strip().lower()
        if mode == "vector":
            specs.append(EvalModeSpec(label="vector", mode="vector", alpha=1.0, use_rerank=False))
            if with_rerank:
                specs.append(EvalModeSpec(label="vector+rerank", mode="vector", alpha=1.0, use_rerank=True))
        elif mode == "bm25":
            specs.append(EvalModeSpec(label="bm25", mode="bm25", alpha=0.0, use_rerank=False))
            if with_rerank:
                specs.append(EvalModeSpec(label="bm25+rerank", mode="bm25", alpha=0.0, use_rerank=True))
        elif mode == "hybrid":
            for alpha in alphas:
                alpha_val = float(alpha)
                if not (0.0 <= alpha_val <= 1.0):
                    raise ValueError(f"alpha 必须在 [0, 1] 内: {alpha}")
                label = f"hybrid(alpha={alpha_val:g})"
                specs.append(EvalModeSpec(label=label, mode="hybrid", alpha=alpha_val, use_rerank=False))
                if with_rerank:
                    specs.append(
                        EvalModeSpec(label=f"{label}+rerank", mode="hybrid", alpha=alpha_val, use_rerank=True)
                    )
        else:
            raise ValueError(f"不支持的检索模式: {raw_mode}")
    return specs


def percentile(values: Sequence[float], q: float) -> float:
    """线性插值计算百分位（q 在 0..1 之间）。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = max(0.0, min(1.0, q)) * (len(ordered) - 1)
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return ordered[low]
    weight = pos - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def _score_case(case: EvalCase, hits: Sequence[KnowledgeSearchResult], top_k: int) -> dict[str, Any]:
    sliced = list(hits)[:top_k]
    retrieved_doc_ids = [
        int(hit.metadata["document_id"])
        for hit in sliced
        if isinstance(hit.metadata.get("document_id"), int) and not isinstance(hit.metadata.get("document_id"), bool)
    ]
    retrieved_chunk_ids = [str(hit.chunk_id) for hit in sliced]
    unique_doc_ids = dedupe_preserve_order(retrieved_doc_ids)

    if case.expected_document_ids:
        base_metrics = score_retrieval(case.expected_document_ids, retrieved_doc_ids)
        ndcg = compute_ndcg(case.expected_document_ids, retrieved_doc_ids, k=top_k)
        match_basis = "document_id"
    elif case.expected_chunk_ids:
        expected_set = set(case.expected_chunk_ids)
        matched = expected_set.intersection(retrieved_chunk_ids)
        first_rank = next((rank for rank, cid in enumerate(retrieved_chunk_ids, 1) if cid in expected_set), None)
        base_metrics = {
            "hit_rate": float(bool(matched)),
            "recall": len(matched) / len(expected_set),
            "mrr": (1.0 / first_rank) if first_rank else 0.0,
        }
        ndcg = compute_ndcg(case.expected_chunk_ids, retrieved_chunk_ids, k=top_k)
        match_basis = "chunk_id"
    else:
        # 近似口径：单个 chunk 仅映射为其命中的首个关键词用于二元 NDCG 位置折损，
        # 避免同一 chunk 同时包含多个关键词时在单位置重复计入 DCG 增益。
        expected_lower = [kw.lower() for kw in case.expected_keywords]
        matched_keywords: set[str] = set()
        first_rank: int | None = None
        rel_labels: list[str] = []
        for rank, hit in enumerate(sliced, 1):
            haystack = (hit.content or "").lower()
            hit_kw = next((kw for kw in expected_lower if kw in haystack), None)
            if hit_kw is not None:
                if first_rank is None:
                    first_rank = rank
                rel_labels.append(hit_kw)
            else:
                rel_labels.append(f"__miss_{rank}")
            for kw in expected_lower:
                if kw in haystack:
                    matched_keywords.add(kw)
        base_metrics = {
            "hit_rate": float(bool(matched_keywords)),
            "recall": len(matched_keywords) / len(expected_lower),
            "mrr": (1.0 / first_rank) if first_rank else 0.0,
        }
        ndcg = compute_ndcg(expected_lower, rel_labels, k=top_k)
        match_basis = "keyword"

    return {
        "match_basis": match_basis,
        "hit_at_k": round(base_metrics["hit_rate"], 6),
        "recall_at_k": round(base_metrics["recall"], 6),
        "mrr_at_k": round(base_metrics["mrr"], 6),
        "ndcg_at_k": round(ndcg, 6),
        "unique_doc_count": len(unique_doc_ids),
        "retrieved_document_ids": unique_doc_ids,
    }


def _aggregate_metrics(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    count = len(records)
    if count == 0:
        return {
            "case_count": 0,
            "hit_at_k": 0.0,
            "recall_at_k": 0.0,
            "mrr_at_k": 0.0,
            "ndcg_at_k": 0.0,
            "unique_docs_avg": 0.0,
            "avg_latency_ms": 0.0,
            "p50_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "degraded_count": 0,
        }
    latencies = [float(r["elapsed_ms"]) for r in records]
    return {
        "case_count": count,
        "hit_at_k": round(sum(float(r["hit_at_k"]) for r in records) / count, 6),
        "recall_at_k": round(sum(float(r["recall_at_k"]) for r in records) / count, 6),
        "mrr_at_k": round(sum(float(r["mrr_at_k"]) for r in records) / count, 6),
        "ndcg_at_k": round(sum(float(r["ndcg_at_k"]) for r in records) / count, 6),
        "unique_docs_avg": round(sum(float(r["unique_doc_count"]) for r in records) / count, 4),
        "avg_latency_ms": round(sum(latencies) / count, 2),
        "p50_latency_ms": round(percentile(latencies, 0.5), 2),
        "p95_latency_ms": round(percentile(latencies, 0.95), 2),
        "degraded_count": sum(1 for r in records if r.get("degraded_backends")),
    }


def _summarize_query(query: str, *, include_query: bool) -> str:
    if not include_query:
        return f"[redacted len={len(query)}]"
    compact = " ".join(query.split())
    return compact if len(compact) <= 60 else f"{compact[:57]}..."


async def run_mode_comparison(
    *,
    cases: Sequence[EvalCase],
    mode_specs: Sequence[EvalModeSpec],
    knowledge_base_ids: list[int],
    top_k: int,
    retriever_factory: RetrieverFactory,
    include_query: bool = False,
) -> dict[str, Any]:
    """执行多模式横向对比评测并返回可序列化的汇总报告。"""
    mode_reports: list[dict[str, Any]] = []
    for spec in mode_specs:
        retriever = retriever_factory(spec, top_k)
        records: list[dict[str, Any]] = []
        missed_cases: list[dict[str, Any]] = []
        for case in cases:
            started = perf_counter()
            hits, diag = await retriever.search_with_diagnostics(
                query=case.query,
                knowledge_base_ids=knowledge_base_ids,
                top_k=top_k,
                use_rerank=spec.use_rerank,
            )
            elapsed_ms = float(diag.elapsed_ms) if getattr(diag, "elapsed_ms", 0.0) > 0 else (perf_counter() - started) * 1000
            scored = _score_case(case, hits, top_k)
            record: dict[str, Any] = {
                "id": case.id,
                "category": case.category,
                "elapsed_ms": round(elapsed_ms, 2),
                "degraded_backends": list(getattr(diag, "degraded_backends", []) or []),
                "rerank_applied": bool(getattr(diag, "rerank_applied", False)),
                **scored,
            }
            records.append(record)
            if record["hit_at_k"] <= 0.0:
                missed_cases.append(
                    {
                        "id": case.id,
                        "category": case.category,
                        "query": _summarize_query(case.query, include_query=include_query),
                        "match_basis": record["match_basis"],
                        "retrieved_document_ids": record["retrieved_document_ids"],
                    }
                )

        categories: dict[str, list[dict[str, Any]]] = {}
        for rec in records:
            categories.setdefault(rec["category"], []).append(rec)

        mode_reports.append(
            {
                "label": spec.label,
                "mode": spec.mode,
                "alpha": spec.alpha,
                "use_rerank": spec.use_rerank,
                "metrics": _aggregate_metrics(records),
                "by_category": {cat: _aggregate_metrics(items) for cat, items in sorted(categories.items())},
                "missed_cases": missed_cases,
            }
        )

    return {
        "top_k": top_k,
        "case_count": len(cases),
        "knowledge_base_ids": list(knowledge_base_ids),
        "modes": mode_reports,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """将对比报告渲染为清晰的 Markdown 表格。"""
    top_k = report["top_k"]
    lines = [
        f"# RAG 多模式离线对比评测报告（Top-{top_k}）",
        "",
        f"- 用例数：{report['case_count']}",
        f"- 知识库 ID：{report['knowledge_base_ids']}",
        "",
        "## 模式总览",
        "",
        f"| 模式 | Hit@{top_k} | Recall@{top_k} | MRR@{top_k} | NDCG@{top_k} | 去重文档均值 | 平均耗时(ms) | P50(ms) | P95(ms) | 降级次数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode_item in report["modes"]:
        m = mode_item["metrics"]
        lines.append(
            f"| {mode_item['label']} | {m['hit_at_k']:.4f} | {m['recall_at_k']:.4f} | "
            f"{m['mrr_at_k']:.4f} | {m['ndcg_at_k']:.4f} | {m['unique_docs_avg']:.2f} | "
            f"{m['avg_latency_ms']:.2f} | {m['p50_latency_ms']:.2f} | {m['p95_latency_ms']:.2f} | "
            f"{m['degraded_count']} |"
        )

    # 分组统计
    all_categories = sorted({cat for item in report["modes"] for cat in item.get("by_category", {})})
    if all_categories:
        lines.extend(["", "## 按分类指标", ""])
        for cat in all_categories:
            lines.append(f"### 分类：{cat}")
            lines.append("")
            lines.append(f"| 模式 | 用例数 | Hit@{top_k} | Recall@{top_k} | MRR@{top_k} | NDCG@{top_k} |")
            lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
            for mode_item in report["modes"]:
                cat_m = mode_item.get("by_category", {}).get(cat)
                if not cat_m:
                    continue
                lines.append(
                    f"| {mode_item['label']} | {cat_m['case_count']} | {cat_m['hit_at_k']:.4f} | "
                    f"{cat_m['recall_at_k']:.4f} | {cat_m['mrr_at_k']:.4f} | {cat_m['ndcg_at_k']:.4f} |"
                )
            lines.append("")

    # 未命中用例汇总
    lines.extend(["## 未命中用例", ""])
    any_missed = False
    for mode_item in report["modes"]:
        missed = mode_item.get("missed_cases") or []
        if not missed:
            continue
        any_missed = True
        lines.append(f"- **{mode_item['label']}** ({len(missed)}):")
        for case in missed[:20]:
            lines.append(
                f"  - `{case['id']}` [{case['category']}] ({case['match_basis']}) {case['query']} -> docs={case['retrieved_document_ids']}"
            )
    if not any_missed:
        lines.append("- 所有模式均无未命中用例。")
    lines.append("")
    return "\n".join(lines)


@dataclass(slots=True)
class _DryRunHit:
    chunk_id: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0


@dataclass(slots=True)
class _DryRunDiagnostics:
    retrieval_mode: str = "hybrid"
    alpha_used: float = 0.5
    elapsed_ms: float = 0.0
    degraded_backends: list[str] = field(default_factory=list)
    rerank_applied: bool = False


class _DryRunRetriever:
    """无外部依赖的离线模拟检索器，供 --dry-run 校验评测管线。"""

    def __init__(self, spec: EvalModeSpec, cases: Sequence[EvalCase]) -> None:
        self.spec = spec
        self._by_query = {case.query: case for case in cases}

    async def search_with_diagnostics(
        self,
        *,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int | None = None,
        use_rerank: bool | None = None,
    ) -> tuple[list[_DryRunHit], _DryRunDiagnostics]:
        del knowledge_base_ids
        case = self._by_query.get(query)
        limit = top_k or 5
        hits: list[_DryRunHit] = []
        if case is not None:
            docs = case.expected_document_ids or [1]
            chunks = case.expected_chunk_ids or [f"dry-{idx}" for idx in range(len(docs))]
            keywords = case.expected_keywords or ["sample"]
            for i in range(min(limit, max(len(docs), 1))):
                doc_id = docs[i] if i < len(docs) else 9999 + i
                chunk_id = chunks[i] if i < len(chunks) else f"dry-extra-{i}"
                content = f"dry-run content {' '.join(keywords)}" if i == 0 else "dry-run filler"
                hits.append(
                    _DryRunHit(
                        chunk_id=chunk_id,
                        content=content,
                        metadata={"knowledge_base_id": 1, "document_id": doc_id, "chunk_index": i},
                        score=round(1.0 / (i + 1), 4),
                    )
                )
        diag = _DryRunDiagnostics(
            retrieval_mode=self.spec.mode,
            alpha_used=self.spec.alpha,
            elapsed_ms=1.0,
            rerank_applied=bool(use_rerank),
        )
        return hits, diag


def _default_real_retriever_factory(spec: EvalModeSpec, top_k: int) -> KnowledgeRetriever:
    from app.plugin.module_ai.config import settings
    from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever

    return KnowledgeRetriever(
        mode=spec.mode,
        alpha=spec.alpha,
        top_k=top_k,
        candidate_multiplier=settings.RETRIEVAL_CANDIDATE_MULTIPLIER,
        auto_adjust_alpha=False,
        min_score=getattr(settings, "RETRIEVAL_MIN_SCORE", 0.0),
        max_chunks_per_doc=getattr(settings, "RETRIEVAL_MAX_CHUNKS_PER_DOC", 0),
        rerank_enabled=spec.use_rerank,
        rerank_candidate_multiplier=int(getattr(settings, "RERANK_CANDIDATE_MULTIPLIER", 3)),
        rerank_min_score=getattr(settings, "RERANK_MIN_SCORE", None),
        rerank_model=str(getattr(settings, "RERANK_MODEL", "") or "") or None,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FastCore RAG 多模式离线对比评测脚本")
    parser.add_argument("--dataset", required=True, help="JSON 或 JSONL 评测集路径")
    parser.add_argument("--modes", default="vector,bm25,hybrid", help="逗号分隔模式列表: vector,bm25,hybrid")
    parser.add_argument("--alphas", default="0.3,0.5,0.7", help="hybrid 模式使用的 alpha 列表，逗号分隔")
    parser.add_argument("--top-k", type=int, default=5, help="评估截断 K（默认 5）")
    parser.add_argument("--with-rerank", action="store_true", help="为每个模式额外追加开启 Rerank 的对比组")
    parser.add_argument("--knowledge-base-ids", default="", help="逗号分隔的知识库 ID 列表（真实执行模式必填）")
    parser.add_argument("--output-json", default="", help="输出 JSON 报告路径")
    parser.add_argument("--output-md", default="", help="输出 Markdown 报告路径")
    parser.add_argument("--dry-run", action="store_true", help="使用本地 mock 检索器跑通流程，不连接外部服务")
    parser.add_argument("--include-query", action="store_true", help="未命中列表中输出截断后的 query 摘要（默认脱敏）")
    return parser.parse_args(argv)


def _parse_int_list(raw: str) -> list[int]:
    if not raw.strip():
        return []
    return [int(part.strip()) for part in raw.split(",") if part.strip()]


def _parse_float_list(raw: str) -> list[float]:
    if not raw.strip():
        return []
    return [float(part.strip()) for part in raw.split(",") if part.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.top_k < 1:
        raise SystemExit("--top-k 必须 >= 1")
    cases = load_eval_dataset(args.dataset)
    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    alphas = _parse_float_list(args.alphas)
    mode_specs = build_mode_specs(modes=modes, alphas=alphas, with_rerank=args.with_rerank)
    kb_ids = _parse_int_list(args.knowledge_base_ids)

    if args.dry_run:
        if not kb_ids:
            kb_ids = [1]
        factory: RetrieverFactory = lambda spec, _top_k: _DryRunRetriever(spec, cases)  # noqa: E731
    else:
        if not kb_ids:
            raise SystemExit("真实执行模式必须指定 --knowledge-base-ids")
        factory = _default_real_retriever_factory

    report = asyncio.run(
        run_mode_comparison(
            cases=cases,
            mode_specs=mode_specs,
            knowledge_base_ids=kb_ids,
            top_k=args.top_k,
            retriever_factory=factory,
            include_query=args.include_query,
        )
    )
    md_text = render_markdown_report(report)

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.output_md:
        out_md = Path(args.output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_text, encoding="utf-8")
    else:
        print(md_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
