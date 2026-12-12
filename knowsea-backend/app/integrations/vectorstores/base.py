"""向量库统一接口。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session


@dataclass
class ScoredChunk:
    """召回结果：切片 ID 与相似度。正文和元数据由调用方回业务库取。"""
    chunk_id: str
    score: float
    payload: dict[str, Any] | None = None


class VectorStore(ABC):
    """所有向量库实现的基类。

    设计原则（对应规划文档）：
      - 业务数据库是事实来源，向量库只是可重建的索引
      - 向量库只返回 chunk_id + score，正文回业务库取
      - 清空向量库后可从业务库全量重建
    """

    @abstractmethod
    def search(
        self,
        db: Session,
        query: str,
        top_k: int = 20,
        kb_ids: list[str] | None = None,
    ) -> list[ScoredChunk]:
        """召回候选切片。"""
        raise NotImplementedError

    def upsert(self, items: list[dict[str, Any]]) -> int:
        """写入/更新向量（练手骨架，各实现按需覆盖）。"""
        raise NotImplementedError("该向量库实现暂未支持写入")

    def delete_chunks(self, chunk_ids: list[str]) -> None:
        """Optional cleanup for superseded or incomplete index entries."""

    def rebuild_from_db(self, db: Session) -> int:
        """从业务库全量重建索引（练手骨架）。"""
        raise NotImplementedError("该向量库实现暂未支持重建")
