"""练手版向量库：用关键词 + 字符二元组模拟召回，零外部依赖。

它是 VectorStore 的默认实现，让项目在不装 Milvus/Qdrant 时也能跑通全链路。
"""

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
    ) -> list[ScoredChunk]:
        with Timer() as timer:
            stmt = select(Chunk).join(Document).where(published_chunk())
            if kb_ids:
                stmt = stmt.where(Chunk.kb_id.in_(kb_ids))

            q_grams = _bigrams(query)
            scored: list[ScoredChunk] = []
            for chunk in db.scalars(stmt).all():
                text = chunk.search_text or chunk.content
                c_grams = _bigrams(text)
                similarity = len(q_grams & c_grams) / max(1, len(q_grams))
                keyword = sum(1 for g in q_grams if g in text.lower()) / max(1, len(q_grams))
                score = 0.6 * similarity + 0.4 * keyword
                if score <= 0:
                    continue
                scored.append(ScoredChunk(chunk_id=chunk.id, score=round(min(score, 0.999), 4)))

            scored.sort(key=lambda c: c.score, reverse=True)
        self.last_took_ms = timer.elapsed_ms
        return scored[:top_k]
