"""Qdrant 向量库适配器（骨架）。

接入步骤（留给你练手完善）：
  1. pip install qdrant-client
  2. 启动 Qdrant（Docker Compose）
  3. 实现 search / upsert / rebuild_from_db
  4. .env 设置 VECTOR_STORE=qdrant

Qdrant 与 Milvus 的差别主要在客户端 API 和过滤语法，接口契约相同。
"""

from typing import Any

from sqlalchemy.orm import Session

from app.integrations.vectorstores.base import ScoredChunk, VectorStore


class QdrantVectorStore(VectorStore):
    def __init__(self, host: str = "localhost", port: int = 6333,
                 collection: str = "knowsea_chunks") -> None:
        self.host = host
        self.port = port
        self.collection = collection
        self._client: Any = None

    def _connect(self) -> None:
        if self._client is not None:
            return
        try:
            from qdrant_client import QdrantClient
        except ImportError as exc:
            raise RuntimeError(
                "使用 Qdrant 需要先安装：pip install qdrant-client"
            ) from exc
        self._client = QdrantClient(host=self.host, port=self.port)

    def search(self, db: Session, query: str, top_k: int = 20,
               kb_ids: list[str] | None = None) -> list[ScoredChunk]:
        # 真实实现：Embedding (query) → client.query_points(...) → 映射 chunk_id
        self._connect()
        raise NotImplementedError(
            "Qdrant 检索待实现：需要接 Embedding Provider 并写入向量后使用"
        )

    def upsert(self, items: list[dict[str, Any]]) -> int:
        self._connect()
        raise NotImplementedError("Qdrant 写入待实现")

    def rebuild_from_db(self, db: Session) -> int:
        self._connect()
        raise NotImplementedError("Qdrant 重建待实现")
