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

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.utils import Timer
from app.db.models import Chunk, Document, KnowledgeBase
from app.db.publication import published_chunk
from app.integrations.vectorstores import MilvusVectorStore, get_vector_store
from app.integrations.vectorstores.keyword import KeywordVectorStore
from app.schemas.retrieval import (
    RetrievedChunk,
    RouteStat,
    SearchRequest,
    SearchResponse,
)
from app.services.access import published_document
from app.services import profiles
from app.services.model_tuning import rerank_policy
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


def _eligible(kb_ids, access: AccessScope | None, filters: dict):
    """关键词计分前和向量结果回填时使用同一组条件。"""
    conditions = [Chunk.kb_id == Document.kb_id,
                  Document.kb_id.in_(select(KnowledgeBase.id).where(KnowledgeBase.status == "active"))]
    if kb_ids is not None:
        conditions.append(Document.kb_id.in_(kb_ids))
    if access is not None and not access.is_admin:
        if access.extra.get('blocked'):
            conditions.append(Document.id.not_in(access.extra['blocked']))
        if access.security_levels is not None:
            conditions.append(Document.security_level.in_(access.security_levels))
        if access.departments is not None:
            conditions.append(Document.department.in_(access.departments))
    for key, column in _FILTER_FIELDS.items():
        value = filters.get(key)
        if value not in (None, "", [], {}):
            conditions.append(column.in_([str(v) for v in value]) if isinstance(value, (list, tuple, set))
                              else column == str(value))
    if access and 'tiers' in access.extra:
        conditions.append(published_document())
    elif filters.get("valid_only", settings.retrieve_valid_only):
        conditions.append(or_(Document.valid_to.is_(None), Document.valid_to == "",
                              Document.valid_to >= date.today().isoformat()))
    if settings.retrieval_min_quality > 0:
        conditions.append(Chunk.quality_score >= settings.retrieval_min_quality)
    return and_(*conditions)


def _recall(db, store, request, kb_ids, eligible, depth, access=None):
    def fetch(routes):
        ids = {item.chunk_id for hits in routes.values() for item in hits}
        if not ids:
            return {}
        rows = db.execute(select(Chunk, Document.title).join(Document).where(
            Chunk.id.in_(ids), published_chunk(), eligible))
        return {chunk.id: (chunk, title) for chunk, title in rows}

    vector_options = {}
    if isinstance(store, MilvusVectorStore) and access and 'tiers' in access.extra:
        # 旧集合没有文档属性。限制排除表达式大小，超限时只走带完整权限谓词的 SQL 召回。
        allowed = and_(
            Chunk.kb_id == Document.kb_id,
            published_document(),
            published_chunk(),
            Document.security_level.in_(access.security_levels),
        )
        if access.extra["blocked"]:
            allowed &= Document.id.not_in(access.extra["blocked"])
        # 新旧版本并存时，NULL 版本与当前版本比较为 UNKNOWN；NOT UNKNOWN 不会命中。
        blocked = list(db.scalars(
            select(Chunk.id).join(Document)
            .where(Chunk.kb_id.in_(kb_ids), allowed.is_not(True))
            .limit(4097)
        ))
        if len(blocked) > 4096:
            logger.info('受限切片较多，本次使用权限过滤后的关键词召回')
            store = KeywordVectorStore()
        elif blocked:
            vector_options['excluded_chunks'] = blocked
    if not isinstance(store, KeywordVectorStore):
        # 对索引中的过期 ID 仍执行 SQL 复核，过滤后不足时最多扩大两次。
        limit = depth
        for _ in range(3):
            routes = store.search_routes(db=db, query=request.query, top_k=limit, kb_ids=kb_ids, **vector_options)
            if request.mode != "hybrid":
                wanted = "dense" if request.mode == "vector" else "sparse"
                routes = {name: hits for name, hits in routes.items() if name == wanted}
            had_dense = bool(routes.get("dense"))
            if "dense" in routes and request.threshold > 0:
                routes["dense"] = [hit for hit in routes["dense"] if hit.score >= request.threshold]
            saturated = any(len(hits) >= limit for hits in routes.values())
            found = fetch(routes)
            if len(found) >= min(request.top_k, depth) or not saturated or limit >= 400:
                break
            limit = min(400, limit * 2)
        if found:
            return ({name: [hit for hit in hits if hit.chunk_id in found][:depth]
                     for name, hits in routes.items()}, found)
        # 有稠密结果但被分数门槛排除时，不用关键词绕过显式阈值。
        if request.threshold and had_dense and not routes["dense"]:
            return routes, {}
        logger.info("%s 未返回可用结果，降级关键词召回", type(store).__name__)
        store = KeywordVectorStore()
    # 关键词后端不冒充 BM25 或向量召回；通过 routes 明示实际通道。
    routes = {"keyword": store.search(db=db, query=request.query, top_k=depth,
                                      kb_ids=kb_ids, eligible=eligible)}
    return routes, fetch(routes)


def _expand_sections(db: Session, top: list[RetrievedChunk], max_chars: int, eligible=None) -> None:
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
            published_chunk(), eligible if eligible is not None else True,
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
        store = get_vector_store(profiles.active(db) if settings.vector_store == "milvus" else None)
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
            eligible = _eligible(kb_ids, access, request.filters)
            routes, chunk_map = _recall(db, store, request, kb_ids, eligible, depth, access)
            if not chunk_map:
                return SearchResponse(query=request.query, mode=request.mode, total=0, chunks=[],
                                      routes=[RouteStat(name=k, hit_count=0, weight=_route_weight(k)) for k in routes],
                                      took_ms=timer.elapsed_ms)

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
                weight = _route_weight(route_name)
                groups.append((ordered, weight))
                route_stats.append(RouteStat(name=route_name, hit_count=len(ordered), weight=weight))

            fused = reciprocal_rank_fusion(groups, k=settings.rrf_k)
            by_id = {c.chunk_id: c for c in candidates}

            enabled, batch_size = rerank_policy(db)
            set_rerank_override(enabled and request.rerank_enabled is not False, batch_size,
                                profiles.active(db, "rerank") if enabled else None)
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
                _expand_sections(db, top, settings.parent_context_max_chars, eligible)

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
