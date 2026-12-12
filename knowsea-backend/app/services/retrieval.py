"""检索服务：向量召回 + 业务库回填，对外契约保持不变。

两段式设计（对应规划文档）：
  1. VectorStore.search() 只返回 chunk_id + score（可能是关键词、Milvus 或 Qdrant）
  2. 本服务按 chunk_id 回业务库取正文、标题、页码等元数据
这样业务库始终是事实来源，向量库清空后可重建。
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.utils import Timer
from app.db.models import Chunk, Document
from app.db.publication import published_chunk
from app.integrations.vectorstores import get_vector_store
from app.integrations.vectorstores.keyword import KeywordVectorStore
from app.schemas.retrieval import RetrievedChunk, SearchRequest, SearchResponse
from app.services.rerank import reciprocal_rank_fusion, rerank_docs

logger = logging.getLogger("knowsea.retrieval")


class RetrievalService:
    def search(self, db: Session, request: SearchRequest) -> SearchResponse:
        store = get_vector_store()

        with Timer() as timer:
            def published_rows(scored):
                return db.execute(select(Chunk, Document.title)
                    .join(Document, Chunk.document_id == Document.id)
                    .where(Chunk.id.in_([s.chunk_id for s in scored]), published_chunk(),
                           *([Document.kb_id.in_(request.knowledge_base_ids)] if request.knowledge_base_ids else []))
                ).all() if scored else []

            # 第一段：向量库召回候选（默认关键词，可切 Milvus / Qdrant）
            scored = store.search(
                db=db,
                query=request.query,
                top_k=request.top_k * 3,   # 多取一些，回填后按阈值过滤
                kb_ids=request.knowledge_base_ids or None,
            )

            rows = published_rows(scored)
            # 仅出现未发布/已退役向量时，也视为没有可用的索引结果。
            if not rows and not isinstance(store, KeywordVectorStore):
                logger.warning("%s 未返回结果，降级关键词召回", type(store).__name__)
                scored = KeywordVectorStore().search(
                    db=db,
                    query=request.query,
                    top_k=request.top_k * 3,
                    kb_ids=request.knowledge_base_ids or None,
                )

                rows = published_rows(scored)

            if not rows:
                return SearchResponse(
                    query=request.query, mode=request.mode,
                    total=0, chunks=[], took_ms=timer.elapsed_ms,
                )

            # 第二段：回业务库取正文与元数据（事实来源）
            chunk_map = {c.id: (c, title) for c, title in rows}

            candidates: list[RetrievedChunk] = []
            for item in scored:
                if item.score < request.threshold:
                    continue
                found = chunk_map.get(item.chunk_id)
                if not found:
                    continue  # 向量库里有但业务库没有 → 以业务库为准，丢弃
                chunk, doc_title = found
                candidates.append(RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_title=doc_title,
                    kb_id=chunk.kb_id,
                    content=chunk.content,
                    score=round(item.score, 4),
                    page_no=chunk.page_no,
                    section_path=chunk.section_path,
                ))

            candidates.sort(key=lambda c: c.score, reverse=True)

            # RRF 融合（当前单路召回，结构已支持多路）→ Rerank → 动态 TopK
            candidate_dicts = [c.model_dump() for c in candidates]
            fused = reciprocal_rank_fusion([(candidate_dicts, 1.0)], k=settings.rrf_k)
            reranked = rerank_docs(request.query, fused)
            by_id = {c.chunk_id: c for c in candidates}
            top = [
                by_id[str(doc["chunk_id"])]
                for doc in reranked
                if str(doc.get("chunk_id")) in by_id
            ][:request.top_k]

        return SearchResponse(
            query=request.query,
            mode=request.mode,
            total=len(candidates),
            chunks=top,
            took_ms=timer.elapsed_ms,
        )


retriever = RetrievalService()
