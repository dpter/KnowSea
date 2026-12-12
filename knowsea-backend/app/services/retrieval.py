"""检索服务：向量召回 + 业务库回填，对外契约保持不变。

两段式设计（对应规划文档）：
  1. VectorStore.search() 只返回 chunk_id + score（可能是关键词、Milvus 或 Qdrant）
  2. 本服务按 chunk_id 回业务库取正文、标题、页码等元数据
这样业务库始终是事实来源，向量库清空后可重建。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.utils import Timer
from app.db.models import Chunk, Document
from app.integrations.vectorstores import get_vector_store
from app.schemas.retrieval import RetrievedChunk, SearchRequest, SearchResponse


class RetrievalService:
    def search(self, db: Session, request: SearchRequest) -> SearchResponse:
        store = get_vector_store()

        with Timer() as timer:
            # 第一段：向量库召回候选（默认关键词，可切 Milvus / Qdrant）
            scored = store.search(
                db=db,
                query=request.query,
                top_k=request.top_k * 3,   # 多取一些，回填后按阈值过滤
                kb_ids=request.knowledge_base_ids or None,
            )

            if not scored:
                return SearchResponse(
                    query=request.query, mode=request.mode,
                    total=0, chunks=[], took_ms=timer.elapsed_ms,
                )

            # 第二段：回业务库取正文与元数据（事实来源）
            ids = [s.chunk_id for s in scored]
            rows = db.execute(
                select(Chunk, Document.title)
                .join(Document, Chunk.document_id == Document.id)
                .where(Chunk.id.in_(ids))
            ).all()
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
            top = candidates[:request.top_k]

        return SearchResponse(
            query=request.query,
            mode=request.mode,
            total=len(candidates),
            chunks=top,
            took_ms=timer.elapsed_ms,
        )


retriever = RetrievalService()
