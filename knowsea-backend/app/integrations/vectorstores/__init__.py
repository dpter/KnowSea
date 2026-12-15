"""向量库适配器。

统一接口 VectorStore.search，上层检索服务不关心底层是关键词、Milvus 还是 Qdrant。
"""

from app.integrations.vectorstores.base import ScoredChunk, VectorStore
from app.integrations.vectorstores.keyword import KeywordVectorStore
from app.integrations.vectorstores.milvus import MilvusVectorStore
from app.integrations.vectorstores.qdrant import QdrantVectorStore


def get_vector_store(profile=None) -> VectorStore:
    """按配置返回向量库实例。"""
    from app.core.config import settings

    if settings.vector_store == "milvus":
        return MilvusVectorStore(
            host=settings.milvus_host,
            port=settings.milvus_port,
            collection=profile.collection if profile else settings.milvus_collection, profile=profile,
        )
    if settings.vector_store == "qdrant":
        return QdrantVectorStore(
            host=settings.qdrant_host,
            port=settings.qdrant_port,
            collection=settings.qdrant_collection,
        )
    return KeywordVectorStore()


__all__ = [
    "VectorStore", "ScoredChunk", "KeywordVectorStore",
    "MilvusVectorStore", "QdrantVectorStore", "get_vector_store",
]
