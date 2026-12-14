"""练手版向量库：用关键词 + 字符二元组模拟召回，零外部依赖。

它是 VectorStore 的默认实现，让项目在不装 Milvus/Qdrant 时也能跑通全链路。
"""

import heapq
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.utils import Timer
from app.db.models import Chunk, Document
from app.db.publication import published_chunk
from app.integrations.vectorstores.base import ScoredChunk, VectorStore


def _bigrams(text: str) -> set[str]:
    normalized = re.sub(r"[\s\W_]+", "", text.lower())
    grams = {normalized[i:i + 2] for i in range(len(normalized) - 1)}
    grams.update(re.findall(r"[a-z0-9]{2,}", text.lower()))
    return grams


class KeywordVectorStore(VectorStore):
    def __init__(self) -> None:
        self.last_took_ms = 0

    def search(
        self,
        db: Session,
        query: str,
        top_k: int = 20,
        kb_ids: list[str] | None = None,
        *,
        eligible=None,
    ) -> list[ScoredChunk]:
        with Timer() as timer:
            stmt = select(Chunk.id, Chunk.search_text, Chunk.content).join(Document).where(published_chunk())
            if kb_ids:
                stmt = stmt.where(Chunk.kb_id.in_(kb_ids))
            if eligible is not None:
                stmt = stmt.where(eligible)
            q_grams = _bigrams(query)
            if not q_grams:
                return []

            def candidates():
                for ident, search_text, content in db.execute(stmt.execution_options(yield_per=256)):
                    text = (search_text or content).lower()
                    similarity = len(q_grams & _bigrams(text)) / len(q_grams)
                    keyword = sum(g in text for g in q_grams) / len(q_grams)
                    score = 0.6 * similarity + 0.4 * keyword
                    if score > 0:
                        yield ScoredChunk(chunk_id=ident, score=round(min(score, 0.999), 4))

            top = heapq.nsmallest(top_k, candidates(), key=lambda c: (-c.score, c.chunk_id))
        self.last_took_ms = timer.elapsed_ms
        return top
