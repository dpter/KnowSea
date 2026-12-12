"""Milvus 向量库适配器（骨架）。

接入步骤（留给你练手完善）：
  1. pip install pymilvus
  2. 启动 Milvus Standalone（Docker Compose）
  3. 在 __init__ 建立连接，实现 search / upsert / rebuild_from_db
  4. .env 设置 VECTOR_STORE=milvus

search 返回 ScoredChunk(chunk_id, score)，正文由检索服务回业务库取，
这样业务库始终是事实来源，Milvus 可随时重建。
"""

from typing import Any

from sqlalchemy.orm import Session

from app.integrations.vectorstores.base import ScoredChunk, VectorStore


class MilvusVectorStore(VectorStore):
    def __init__(self, host: str = "localhost", port: int = 19530,
                 collection: str = "knowsea_chunks") -> None:
        self.host = host
        self.port = port
        self.collection = collection
        self._client: Any = None

    def _connect(self) -> None:
        if self._client is not None:
            return
        try:
            from pymilvus import MilvusClient
        except ImportError as exc:
            raise RuntimeError(
                "使用 Milvus 需要先安装：pip install pymilvus"
            ) from exc
        self._client = MilvusClient(uri=f"http://{self.host}:{self.port}")

    def search(self, db: Session, query: str, top_k: int = 20,
               kb_ids: list[str] | None = None) -> list[ScoredChunk]:
        # 真实实现：Embedding (query) → client.search(collection, ...) → 映射 chunk_id
        self._connect()
        raise NotImplementedError(
            "Milvus 检索待实现：需要接 Embedding Provider 并写入向量后使用"
        )

    def upsert(self, items: list[dict[str, Any]]) -> int:
        self._connect()
        raise NotImplementedError("Milvus 写入待实现")

    def rebuild_from_db(self, db: Session) -> int:
        self._connect()
        raise NotImplementedError("Milvus 重建待实现")
