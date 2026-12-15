"""多路召回融合与重排序。

- 带权 RRF：按排名融合多个召回来源，不依赖分数尺度
- BGE Reranker：Cross-Encoder 对 (query, passage) 成对打分，缺模型时原样返回
- 动态 TopK：分数断崖处截断，避免机械取满 N 条

重排必须批量推理：20 个候选逐条串行约 1.6s，批处理约 85ms。
"""

from __future__ import annotations

import logging
import math
import threading
from contextvars import ContextVar
from typing import Any

from app.core.config import settings
from app.services import profiles
from app.core.logging_utils import safe_str

logger = logging.getLogger("knowsea.rerank")

_reranker: Any = None
_reranker_tried = False
_reranker_lock = threading.Lock()


def runtime_status() -> str:
    if not settings.rerank_enabled:
        return "disabled"
    if not _reranker_tried:
        return "unloaded"
    return "loaded" if _reranker is not None else "unavailable"


def get_reranker_model() -> Any | None:
    """获取 BGE Reranker 单例；不可用时返回 None。"""
    global _reranker, _reranker_tried
    if _reranker_tried:
        return _reranker
    with _reranker_lock:
        # 双检，且必须"先加载、后置位"：启动预热与首批请求并发时，
        # 先置位会让后来的请求读到 tried=True 而模型仍是 None，静默跳过重排，
        # 表现为同一个问题在启动后前几秒和之后排序结果不一致
        if _reranker_tried:
            return _reranker
        _reranker = _load_reranker()
        _reranker_tried = True
    return _reranker


def _load_reranker(local_path: str | None = None) -> Any | None:
    if not settings.rerank_enabled:
        logger.info("重排已通过 RERANK_ENABLED 关闭")
        return None

    try:
        from FlagEmbedding import FlagReranker
    except ImportError:
        logger.info("未安装 FlagEmbedding，Rerank 已跳过，保留原召回顺序")
        return None

    model_name = local_path or settings.bge_reranker_large or "BAAI/bge-reranker-v2-m3"
    device = settings.bge_reranker_device or "cpu"
    try:
        reranker = FlagReranker(
            model_name_or_path=model_name,
            devices=device,
            use_fp16=settings.bge_reranker_fp16,
            batch_size=settings.rerank_batch_size,
            max_length=512,
            # 归一化成 0-1 概率：断崖阈值和拒答阈值都依赖可比量纲，原始 logit 无界
            normalize=True,
        )
    except Exception as exc:
        logger.warning("BGE Reranker 初始化失败，将跳过重排：%s", safe_str(exc))
        return None
    logger.info("BGE Reranker 初始化成功：%s（%s）", model_name, device)
    return reranker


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


def _clip(text: str) -> str:
    """重排模型上下文上限 512 token，超长正文截断，避免尾部证据被静默丢弃。"""
    limit = max(1, settings.rerank_max_chars)
    return text if len(text) <= limit else text[:limit]


# 单次检索的重排开关覆盖；None 表示用全局配置。
# 必须是 ContextVar 而非模块级变量：问答接口是同步 def，跑在 AnyIO 线程池里，
# 用全局变量会让并发请求互相覆盖开关，A 请求关掉重排会导致 B 请求也不重排。
_request_rerank_override: ContextVar[bool | None] = ContextVar("rerank_override", default=None)
_request_batch: ContextVar[int | None] = ContextVar("rerank_batch", default=None)


_request_profile = ContextVar("rerank_profile", default=None)


def set_rerank_override(value: bool | None, batch_size: int | None = None, profile=None) -> None:
    _request_profile.set(profile)
    _request_batch.set(batch_size)
    _request_rerank_override.set(value)


def score_passages(question: str, texts: list[str], batch_size: int, profile=None) -> list[float]:
    """在线重排与诊断使用相同的截断、推理和完整性检查。"""
    profile = profile or _request_profile.get()
    model = profiles.load(profile) if profile and profile.folder else get_reranker_model()
    if model is None:
        return []
    pairs = [[question, _clip(text.strip())] for text in texts]
    scores = model.compute_score(pairs, batch_size=batch_size, max_length=512)
    if isinstance(scores, float):
        scores = [scores]
    values = [float(score) for score in scores]
    if len(values) != len(texts) or not all(math.isfinite(v) for v in values):
        raise ValueError("重排返回了无效分数")
    return values


def rerank_docs(question: str, docs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """有模型时重排并动态截断；返回 (结果, 是否真的应用了重排)。"""
    if not docs or not question:
        return docs, False
    if _request_rerank_override.get() is False:
        return docs, False
    texts = [d.get("content") or d.get("text") or "" for d in docs]
    try:
        scores = score_passages(question, texts, _request_batch.get() or settings.rerank_batch_size)
        if not scores:
            return docs, False
        scored = []
        for doc, value in zip(docs, scores, strict=True):
            item = dict(doc)
            item["score"] = value
            item["rerank_score"] = value
            scored.append(item)
        scored.sort(key=lambda x: x["score"], reverse=True)
        return dynamic_topk(scored), True
    except Exception as exc:
        logger.warning("BGE Rerank 打分失败，保留原顺序：%s", safe_str(exc))
        return docs, False
