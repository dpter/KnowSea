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

def _route_weight(name: str) -> float:
    """通道权重：稠密负责语义，稀疏负责精确术语，默认等权。

    每次调用都从 settings 读，不在模块导入时固化成字典——
    否则改配置后必须重启进程才生效，与"档位配置免重启"的设计相矛盾。
    """
    if name == "dense":
        return settings.dense_route_weight
    if name == "sparse":
        return settings.sparse_route_weight
    return 1.0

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


def _expand_sections(db: Session, top: list[RetrievedChunk], max_chars: int) -> None:
    """父子切片的"父"：为每个命中切片补上同一章节内相邻的已发布切片正文。

    检索和重排都只看小切片（命中准），大模型读到的是它所在的整段（看得全）。
    父块不单独存储：同一文档里章节路径相同的切片就是它的兄弟，按顺序就近取，
    直到用完字数预算。引用仍指向命中的小切片，页码和章节保持精确。
    """
    if not top or max_chars <= 0:
        return
    # 只捞命中切片所在的那几个章节，不按文档全量捞：
    # 实测单个文档最多 592 个切片，按文档捞会把上千条正文读进内存，
    # 是检索热路径上最贵的一步；章节维度通常只有几条到几十条
    wanted = {(item.document_id, item.section_path) for item in top if item.section_path}
    if not wanted:
        return
    document_ids = list({document_id for document_id, _ in wanted})
    section_paths = list({section for _, section in wanted})
    rows = db.execute(
        select(Chunk).join(Document, Chunk.document_id == Document.id).where(
            Chunk.document_id.in_(document_ids),
            Chunk.section_path.in_(section_paths),
            published_chunk(),
        )
    ).scalars().all()

    # 上面的 IN 组合是笛卡尔超集，按 (文档, 章节) 精确分组后才使用
    by_section: dict[tuple[str, str | None], list[Chunk]] = {}
    for row in rows:
        by_section.setdefault((row.document_id, row.section_path), []).append(row)
    for siblings in by_section.values():
        siblings.sort(key=lambda c: (c.block_order if c.block_order is not None else 0, c.id))

    for item in top:
        siblings = by_section.get((item.document_id, item.section_path))
        if not siblings or len(siblings) < 2:
            continue
        positions = [index for index, c in enumerate(siblings) if c.id == item.chunk_id]
        if not positions:
            continue
        position = positions[0]
        chosen: list[Chunk] = []
        used = 0
        before, after = position - 1, position + 1
        while before >= 0 or after < len(siblings):
            # 两侧交替扩展，每次取距离最近的一片；距离相同时 min 比较下标，
            # 前文下标更小所以优先取前文（tests/test_chunk_governance.py 锁定了这个行为）
            options = []
            if after < len(siblings):
                options.append((after - position, after))
            if before >= 0:
                options.append((position - before, before))
            target = min(options)[1]
            length = len(siblings[target].content or "")
            if used + length > max_chars:
                if target == after:
                    after = len(siblings)
                else:
                    before = -1
                continue
            chosen.append(siblings[target])
            used += length
            if target == after:
                after += 1
            else:
                before -= 1
        if chosen:
            chosen.sort(key=lambda c: c.block_order if c.block_order is not None else 0)
            item.section_context = "\n\n".join(c.content for c in chosen)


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
            min_quality = settings.retrieval_min_quality
            for chunk_id, entry in per_chunk.items():
                dense = entry["routes"].get("dense")
                # 阈值只对可比量纲的稠密分生效；稀疏分是词法内积，不能与余弦阈值比较
                if dense and request.threshold > 0 and dense["score"] < request.threshold:
                    if not entry["routes"].get("sparse"):
                        continue
                chunk = entry["chunk"]
                # 质量分门槛：入库时算出来的分数必须真的影响召回，否则只是页面上的装饰数字
                if min_quality > 0 and (chunk.quality_score or 0.0) < min_quality:
                    continue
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
                weight = _route_weight(route_name)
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

            # 重排只看小切片；确定最终结果后，再为每条补上所在章节的相邻正文
            if request.expand_context if request.expand_context is not None else settings.parent_context_enabled:
                _expand_sections(db, top, settings.parent_context_max_chars)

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
