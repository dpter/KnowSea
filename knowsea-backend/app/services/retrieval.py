"""检索服务：多路召回 → 权限裁剪 → RRF 融合 → 重排 → 业务库回填。

两段式设计（对应规划文档）：
  1. VectorStore.search_routes() 按通道返回 chunk_id + score（稠密 / 稀疏 / 关键词）
  2. 本服务按 chunk_id 回业务库取正文、标题、页码等元数据
这样业务库始终是事实来源，向量库清空后可重建。

排序链路：
  多路召回（各自排序）→ RRF 按排名融合（分数量纲不可比，所以只看排名）
  → Cross-Encoder 重排 → 动态 TopK 断崖截断 → 截取 top_k

权限裁剪发生在召回阶段之前和回填阶段：越权切片不会进入候选集。
"""

import logging
from datetime import date
from typing import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.utils import Timer
from app.db.models import Chunk, Document
from app.db.publication import published_chunk
from app.integrations.vectorstores import get_vector_store
from app.integrations.vectorstores.base import ScoredChunk
from app.integrations.vectorstores.keyword import KeywordVectorStore
from app.schemas.retrieval import RetrievedChunk, RouteStat, SearchRequest, SearchResponse
from app.services.rerank import reciprocal_rank_fusion, rerank_docs, set_rerank_override

logger = logging.getLogger("knowsea.retrieval")

# 通道权重：稠密负责语义，稀疏负责精确术语，默认等权
ROUTE_WEIGHTS = {
    "dense": settings.dense_route_weight,
    "sparse": settings.sparse_route_weight,
    "keyword": 1.0,
    "default": 1.0,
}

# 允许的元数据过滤键：白名单，避免任意字段被拼进查询
_FILTER_FIELDS = {
    "department": Document.department,
    "security_level": Document.security_level,
    "version": Document.version,
}


def _image_urls(chunk: Chunk) -> list[str]:
    """把切片关联的图片转成可访问地址；图片必须经接口读取，不直接暴露对象存储。"""
    urls: list[str] = []
    for item in chunk.image_refs or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name:
            urls.append(f"{settings.api_prefix}/documents/{chunk.document_id}/images/{name}")
    return urls


def _apply_filters(stmt, filters: dict | None):
    """把请求里的元数据过滤条件落到 SQL；未知键一律忽略。"""
    if not filters:
        # 默认只召回仍在有效期内的文档：失效制度继续参与召回会给出过期答案
        if settings.retrieve_valid_only:
            today = date.today().isoformat()
            stmt = stmt.where(or_(Document.valid_to.is_(None), Document.valid_to == "",
                                  Document.valid_to >= today))
        return stmt

    for key, column in _FILTER_FIELDS.items():
        value = filters.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (list, tuple, set)):
            stmt = stmt.where(column.in_([str(v) for v in value]))
        else:
            stmt = stmt.where(column == str(value))

    if filters.get("valid_only", settings.retrieve_valid_only):
        today = date.today().isoformat()
        stmt = stmt.where(or_(Document.valid_to.is_(None), Document.valid_to == "",
                              Document.valid_to >= today))
    return stmt


class RetrievalService:
    def search(
        self,
        db: Session,
        request: SearchRequest,
        access: AccessScope | None = None,
    ) -> SearchResponse:
        store = get_vector_store()
        depth = (request.recall_depth
                 or max(request.top_k * settings.recall_depth_multiplier, request.top_k))

        # 权限裁剪必须先于召回：用户可见范围与请求范围求交集
        kb_ids = request.knowledge_base_ids or None
        if access is not None:
            if access.denies_all():
                logger.info("用户 %s 无可见知识库，检索短路", access.username or access.user_id)
                return SearchResponse(query=request.query, mode=request.mode, total=0,
                                      chunks=[], took_ms=0)
            kb_ids = access.restrict_kb_ids(kb_ids)
            if kb_ids is not None and not kb_ids:
                return SearchResponse(query=request.query, mode=request.mode, total=0,
                                      chunks=[], took_ms=0)

        with Timer() as timer:
            def fetch_rows(chunk_ids: Iterable[str]):
                ids = list(dict.fromkeys(chunk_ids))
                if not ids:
                    return []
                stmt = (select(Chunk, Document.title)
                        .join(Document, Chunk.document_id == Document.id)
                        .where(Chunk.id.in_(ids), published_chunk()))
                if kb_ids is not None:
                    stmt = stmt.where(Document.kb_id.in_(kb_ids))
                if access is not None and not access.is_admin:
                    if access.security_levels is not None:
                        stmt = stmt.where(Document.security_level.in_(access.security_levels))
                    if access.departments is not None:
                        stmt = stmt.where(Document.department.in_(access.departments))
                stmt = _apply_filters(stmt, request.filters)
                return db.execute(stmt).all()

            # 第一段：多路召回
            routes: dict[str, list[ScoredChunk]] = store.search_routes(
                db=db, query=request.query, top_k=depth, kb_ids=kb_ids,
            )
            # 按请求模式裁剪通道：vector 只走稠密语义，bm25 只走稀疏词法，hybrid 两路都走
            if request.mode != "hybrid" and routes:
                wanted = "dense" if request.mode == "vector" else "sparse"
                routes = {name: hits for name, hits in routes.items() if name == wanted}
            all_ids = [item.chunk_id for hits in routes.values() for item in hits]
            rows = fetch_rows(all_ids)
            # 只召回未发布 / 已退役的向量时，同样视为索引不可用，降级关键词召回。
            if not rows and not isinstance(store, KeywordVectorStore):
                logger.warning("%s 未返回可用结果，降级关键词召回", type(store).__name__)
                routes = {"keyword": KeywordVectorStore().search(
                    db=db, query=request.query, top_k=depth, kb_ids=kb_ids,
                )}
                rows = fetch_rows([item.chunk_id for item in routes["keyword"]])

            if not rows:
                return SearchResponse(query=request.query, mode=request.mode,
                                      total=0, chunks=[], took_ms=timer.elapsed_ms)

            # 第二段：回业务库取正文与元数据（事实来源）
            chunk_map = {c.id: (c, title) for c, title in rows}

            # 汇总每个切片在各通道的命中情况；向量库里有但业务库没有的直接丢弃
            per_chunk: dict[str, dict] = {}
            for route_name, hits in routes.items():
                for rank, item in enumerate(hits, start=1):
                    found = chunk_map.get(item.chunk_id)
                    if not found:
                        continue
                    entry = per_chunk.setdefault(item.chunk_id, {"routes": {}, "chunk": found[0],
                                                                "title": found[1]})
                    entry["routes"][route_name] = {"score": item.score, "rank": rank}

            candidates: list[RetrievedChunk] = []
            for chunk_id, entry in per_chunk.items():
                dense = entry["routes"].get("dense")
                # 阈值只对可比量纲的稠密分生效；稀疏分是词法内积，不能与余弦阈值比较
                if dense and request.threshold > 0 and dense["score"] < request.threshold:
                    if not entry["routes"].get("sparse"):
                        continue
                chunk = entry["chunk"]
                primary = dense or next(iter(entry["routes"].values()))
                candidates.append(RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_title=entry["title"],
                    kb_id=chunk.kb_id,
                    content=chunk.content,
                    score=round(float(primary["score"]), 4),
                    page_no=chunk.page_no,
                    section_path=chunk.section_path,
                    routes=sorted(entry["routes"]),
                    retrieval_note=chunk.retrieval_note,
                    images=_image_urls(chunk),
                ))

            if not candidates:
                return SearchResponse(query=request.query, mode=request.mode, total=0,
                                      chunks=[], took_ms=timer.elapsed_ms)

            # RRF 融合：按通道分组，权重来自配置
            groups = []
            route_stats: list[RouteStat] = []
            for route_name, hits in routes.items():
                # 必须带上正文：重排模型要读 (query, passage) 才能打分
                ordered = [
                    {"chunk_id": c.chunk_id, "content": c.content, "score": c.score}
                    for c in candidates
                    if route_name in per_chunk[c.chunk_id]["routes"]
                ]
                # 保持该通道自身的排名顺序
                rank_of = {item.chunk_id: rank for rank, item in enumerate(hits, start=1)}
                ordered.sort(key=lambda d: rank_of.get(d["chunk_id"], 10 ** 6))
                weight = ROUTE_WEIGHTS.get(route_name, 1.0)
                groups.append((ordered, weight))
                route_stats.append(RouteStat(name=route_name, hit_count=len(ordered), weight=weight))

            fused = reciprocal_rank_fusion(groups, k=settings.rrf_k)
            by_id = {c.chunk_id: c for c in candidates}

            set_rerank_override(request.rerank_enabled)
            try:
                reranked, rerank_applied = rerank_docs(request.query, fused)
            finally:
                set_rerank_override(None)
            ordered_ids = [str(doc["chunk_id"]) for doc in reranked if str(doc.get("chunk_id")) in by_id]
            rrf_of = {str(doc["chunk_id"]): doc.get("rrf_score") for doc in fused}
            rerank_of = {str(doc["chunk_id"]): doc.get("rerank_score") for doc in reranked}

            top: list[RetrievedChunk] = []
            for chunk_id in ordered_ids[:request.top_k]:
                item = by_id[chunk_id].model_copy(update={
                    "rrf_score": round(float(rrf_of.get(chunk_id) or 0.0), 6),
                    "rerank_score": (
                        round(float(rerank_of[chunk_id]), 4)
                        if rerank_of.get(chunk_id) is not None else None
                    ),
                })
                top.append(item)

        return SearchResponse(
            query=request.query,
            mode=request.mode,
            total=len(candidates),
            chunks=top,
            took_ms=timer.elapsed_ms,
            routes=route_stats,
            rerank_applied=rerank_applied,
        )


retriever = RetrievalService()
