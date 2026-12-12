"""多路召回融合与重排序（dataset_rag 路线）。

- 带权 RRF：按排名融合多个召回来源，不依赖分数尺度
- BGE Reranker：对候选文本按(query, passage)打分，缺模型时原样返回
- 动态 TopK：分数断崖处截断，避免机械取满 N 条
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import settings
from app.core.logging_utils import safe_str

logger = logging.getLogger("knowsea.rerank")

_reranker: Any = None
_reranker_tried = False


def get_reranker_model() -> Any | None:
    """获取 BGE Reranker 单例；不可用时返回 None。"""
    global _reranker, _reranker_tried
    if _reranker_tried:
        return _reranker
    _reranker_tried = True

    try:
        from FlagEmbedding import FlagReranker
    except ImportError:
        logger.info("未安装 FlagEmbedding，Rerank 已跳过，保留原召回顺序")
        return None

    try:
        _reranker = FlagReranker(
            model_name_or_path=settings.bge_reranker_large or "BAAI/bge-reranker-large",
            device=settings.bge_reranker_device or "cpu",
            use_fp16=settings.bge_reranker_fp16,
        )
        logger.info("BGE Reranker 初始化成功")
    except Exception as exc:
        logger.warning("BGE Reranker 初始化失败，将跳过重排：%s", safe_str(exc))
        _reranker = None
    return _reranker


def reciprocal_rank_fusion(
    source_groups: list[tuple[list[dict[str, Any]], float]],
    k: int | None = None,
    max_results: int | None = None,
) -> list[dict[str, Any]]:
    """带权 RRF 融合，按 chunk_id 去重并累加 1/(k+rank)。"""
    k = k or settings.rrf_k
    score_map: dict[str, float] = {}
    item_map: dict[str, dict[str, Any]] = {}

    for docs, weight in source_groups:
        for rank, doc in enumerate(docs or [], start=1):
            chunk_id = doc.get("chunk_id") or doc.get("id")
            if not chunk_id:
                continue
            chunk_id = str(chunk_id)
            score_map[chunk_id] = score_map.get(chunk_id, 0.0) + weight * (1.0 / (k + rank))
            item_map.setdefault(chunk_id, doc)

    fused = []
    for chunk_id, score in score_map.items():
        item = dict(item_map[chunk_id])
        item["rrf_score"] = score
        fused.append(item)
    fused.sort(key=lambda x: x["rrf_score"], reverse=True)
    return fused[:max_results] if max_results else fused


def dynamic_topk(scored_docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按相邻分差截断：absolute gap 或相对 gap 任一超阈值即停止。"""
    if not scored_docs:
        return []
    max_topk = min(settings.rerank_max_topk, len(scored_docs))
    min_topk = min(settings.rerank_min_topk, max_topk)
    topk = max_topk

    if topk > min_topk:
        for i in range(min_topk - 1, max_topk - 1):
            s1 = float(scored_docs[i].get("score") or 0.0)
            s2 = float(scored_docs[i + 1].get("score") or 0.0)
            gap = s1 - s2
            relative = gap / (abs(s1) + 1e-6)
            if gap >= settings.rerank_gap_abs or relative >= settings.rerank_gap_ratio:
                topk = i + 1
                break
    return scored_docs[:topk]


def rerank_docs(question: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """有模型时重排并动态截断；无模型时原样返回。"""
    if not docs or not question:
        return docs
    model = get_reranker_model()
    if model is None:
        return docs

    texts = [(d.get("content") or d.get("text") or "").strip() for d in docs]
    pairs = [[question, text] for text in texts]
    try:
        scores = model.compute_score(pairs)
        if isinstance(scores, float):
            scores = [scores]
        scored = []
        for doc, score in zip(docs, scores):
            item = dict(doc)
            value = float(score)
            item["score"] = value
            item["rerank_score"] = value
            scored.append(item)
        scored.sort(key=lambda x: x["score"], reverse=True)
        return dynamic_topk(scored)
    except Exception as exc:
        logger.warning("BGE Rerank 打分失败，保留原顺序：%s", safe_str(exc))
        return docs
