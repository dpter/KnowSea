"""Milvus 向量库适配器（真实写入 / 混合检索）。

业务库仍是事实来源：Milvus 只存 chunk_id + kb_id + dense_vector + sparse_vector，
正文与元数据由 RetrievalService 回 MySQL 的 chunks 表取。

检索走两路独立召回（稠密语义 + 稀疏词法），交给上层做 RRF 融合：
  - 稠密路负责同义改写、口语化提问
  - 稀疏路负责编号、型号、条款号、错误码这类精确字符串
两路分数量纲不可比，因此不在这里做分数加权，融合统一由 app.services.rerank 的 RRF 完成。

Embedding 复用 app.lm.embedding 的 BGE-M3 适配器；模型不可用时
upsert 返回 0、search 返回空，由上层降级到关键词召回。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging_utils import safe_str
from app.db.models import Chunk, Document
from app.db.publication import published_chunk
from app.integrations.vectorstores.base import ScoredChunk, VectorStore
from app.lm.embedding import generate_embeddings, generate_query_embedding
from app.services import profiles
from app.services.model_tuning import embedding_batch

logger = logging.getLogger("knowsea.milvus")

DENSE_FIELD = "dense_vector"
SPARSE_FIELD = "sparse_vector"


def _metric() -> str:
    metric = (settings.milvus_metric_type or "COSINE").upper()
    return metric if metric in {"IP", "COSINE", "L2"} else "COSINE"


class MilvusVectorStore(VectorStore):
    def __init__(
        self,
        host: str = "localhost",
        port: int = 19530,
        collection: str = "knowsea_chunks",
        profile=None,
    ) -> None:
        self.profile = profile
        self.host = host
        self.port = port
        self.collection = collection
        self._client: Any = None
        # 集合是否具备稀疏向量字段；老集合首次访问时探测一次
        self._sparse_ready: bool | None = None
        # 每次检索使用独立的 store；过滤补查时复用该次查询向量。
        self._last_query: tuple[str, dict[str, Any]] | None = None

    def _connect(self, timeout=None) -> Any:
        if self._client is not None:
            return self._client
        try:
            from pymilvus import MilvusClient
        except ImportError as exc:
            raise RuntimeError("使用 Milvus 需要先安装：pip install pymilvus") from exc
        self._client = MilvusClient(uri=f"http://{self.host}:{self.port}", timeout=timeout or settings.milvus_timeout)
        return self._client

    # ---------- 集合结构 ----------

    def _field_names(self) -> set[str]:
        client = self._connect()
        if not client.has_collection(collection_name=self.collection, timeout=settings.milvus_timeout):
            return set()
        described = client.describe_collection(collection_name=self.collection)
        return {field.get("name") for field in described.get("fields", [])}

    def _add_sparse_field(self) -> bool:
        """给已存在的集合补稀疏向量字段和索引；失败时返回 False，调用方降级为稠密单路。"""
        from pymilvus import DataType

        client = self._connect()
        try:
            client.add_collection_field(
                collection_name=self.collection,
                field_name=SPARSE_FIELD,
                data_type=DataType.SPARSE_FLOAT_VECTOR,
                desc="BGE-M3 稀疏词法向量，用于精确术语召回",
                # Milvus 要求给已有集合追加向量字段时必须声明可空
                nullable=True,
                timeout=settings.milvus_timeout,
            )
        except Exception as exc:
            logger.warning("Milvus 集合 %s 追加稀疏字段失败：%s", self.collection, safe_str(exc))
            return False

        try:
            index_params = client.prepare_index_params()
            index_params.add_index(
                field_name=SPARSE_FIELD,
                index_type="SPARSE_INVERTED_INDEX",
                metric_type="IP",
            )
            client.create_index(
                collection_name=self.collection,
                index_params=index_params,
                timeout=settings.milvus_timeout,
            )
        except Exception as exc:
            # 字段已加但索引失败时，仍可写入，检索侧会因无索引而跳过稀疏路
            logger.warning("Milvus 稀疏索引创建失败：%s", safe_str(exc))
        logger.info("Milvus 集合 %s 已补充稀疏向量字段；历史数据需 rebuild_from_db 回填", self.collection)
        return True

    def _ensure_collection(self, dim: int, need_sparse: bool) -> bool:
        """确保集合存在且字段齐全，返回稀疏路是否可用。"""
        client = self._connect()
        if client.has_collection(collection_name=self.collection, timeout=settings.milvus_timeout):
            if self._sparse_ready is None:
                fields = self._field_names()
                self._sparse_ready = SPARSE_FIELD in fields
                if need_sparse and not self._sparse_ready:
                    self._sparse_ready = self._add_sparse_field()
            return bool(self._sparse_ready)

        from pymilvus import DataType

        schema = client.create_schema(auto_id=False, enable_dynamic_field=True)
        schema.add_field("chunk_id", DataType.VARCHAR, is_primary=True, max_length=64)
        schema.add_field("kb_id", DataType.VARCHAR, max_length=64)
        schema.add_field(DENSE_FIELD, DataType.FLOAT_VECTOR, dim=dim)

        metric = _metric()
        index_params = client.prepare_index_params()
        index_params.add_index(field_name=DENSE_FIELD, index_type="AUTOINDEX", metric_type=metric)

        if need_sparse:
            schema.add_field(SPARSE_FIELD, DataType.SPARSE_FLOAT_VECTOR)
            index_params.add_index(
                field_name=SPARSE_FIELD,
                index_type="SPARSE_INVERTED_INDEX",
                metric_type="IP",
            )

        client.create_collection(
            collection_name=self.collection,
            schema=schema,
            index_params=index_params,
        )
        self._sparse_ready = need_sparse
        logger.info(
            "Milvus 集合已创建：%s（dim=%d, metric=%s, sparse=%s）",
            self.collection, dim, metric, need_sparse,
        )
        return need_sparse

    # ---------- 写入 ----------

    def upsert(self, items: list[dict[str, Any]]) -> int:
        """写入带向量的切片；没有稠密向量时返回 0，不抛异常。"""
        vectors = [item for item in items if item.get(DENSE_FIELD)]
        if not vectors:
            logger.debug("没有可用向量，跳过 Milvus 写入")
            return 0

        has_sparse = any(item.get(SPARSE_FIELD) for item in vectors)
        want_sparse = settings.milvus_hybrid and has_sparse
        dim = len(vectors[0][DENSE_FIELD])
        sparse_ready = self._ensure_collection(dim, need_sparse=want_sparse)

        data = []
        for item in vectors:
            row: dict[str, Any] = {
                "chunk_id": str(item["chunk_id"]),
                "kb_id": str(item.get("kb_id") or ""),
                DENSE_FIELD: [float(v) for v in item[DENSE_FIELD]],
            }
            sparse = item.get(SPARSE_FIELD)
            if sparse_ready and sparse:
                row[SPARSE_FIELD] = {int(k): float(v) for k, v in sparse.items()}
            data.append(row)

        client = self._connect()
        result = client.upsert(collection_name=self.collection, data=data, timeout=settings.milvus_timeout)
        count = result.get("upsert_count")
        if type(count) is not int:
            raise RuntimeError("Milvus 未返回确认写入数")
        logger.info("Milvus 确认写入：%d/%d 条（sparse=%s）", count, len(data), sparse_ready and has_sparse)
        return count

    def delete_chunks(self, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        client = self._connect()
        if not client.has_collection(collection_name=self.collection, timeout=settings.milvus_timeout):
            return
        for i in range(0, len(chunk_ids), 500):
            client.delete(collection_name=self.collection, ids=chunk_ids[i:i + 500], timeout=settings.milvus_timeout)

    # ---------- 检索 ----------

    def _search_field(
        self,
        client: Any,
        data: list[Any],
        anns_field: str,
        limit: int,
        filt: str,
        metric: str,
    ) -> list[ScoredChunk]:
        results = client.search(
            collection_name=self.collection,
            data=data,
            anns_field=anns_field,
            limit=limit,
            filter=filt,
            output_fields=["chunk_id"],
            search_params={"metric_type": metric},
            consistency_level="Strong",
            timeout=settings.milvus_timeout,
        )
        scored: list[ScoredChunk] = []
        for hit in results[0] if results else []:
            entity = hit.get("entity") or {}
            chunk_id = entity.get("chunk_id") or hit.get("id")
            if not chunk_id:
                continue
            scored.append(ScoredChunk(
                chunk_id=str(chunk_id),
                score=float(hit.get("distance") or hit.get("score") or 0.0),
            ))
        return scored

    def search_routes(
        self,
        db: Session,
        query: str,
        top_k: int = 20,
        kb_ids: list[str] | None = None,
        excluded_chunks: list[str] | None = None,
    ) -> dict[str, list[ScoredChunk]]:
        """稠密 + 稀疏两路独立召回；稀疏不可用时只返回稠密路。"""
        try:
            client = self._connect()
            if not client.has_collection(collection_name=self.collection, timeout=settings.milvus_timeout):
                logger.debug("Milvus 集合不存在：%s", self.collection)
                return {}
        except Exception as exc:
            logger.warning("Milvus 不可用：%s", type(exc).__name__)
            return {}

        cached = self._last_query
        try:
            query_vector = cached[1] if cached and cached[0] == query else profiles.query(self.profile, query, generate_query_embedding)
        except Exception:
            logger.warning("当前向量档案推理失败，改用关键词召回")
            return {}
        if not query_vector or not query_vector.get("dense"):
            logger.info("查询向量不可用，Milvus 返回空结果")
            return {}

        self._last_query = (query, query_vector)
        filt = ""
        if kb_ids:
            filt = f"kb_id in {json.dumps([str(k) for k in kb_ids])}"

        if excluded_chunks:
            denied = f"chunk_id not in {json.dumps(excluded_chunks)}"
            filt = f"{filt} and {denied}" if filt else denied

        routes: dict[str, list[ScoredChunk]] = {}
        try:
            routes["dense"] = self._search_field(
                client,
                data=[[float(v) for v in query_vector["dense"]]],
                anns_field=DENSE_FIELD,
                limit=top_k,
                filt=filt,
                metric=_metric(),
            )
        except Exception as exc:
            logger.warning("Milvus 稠密检索失败：%s", safe_str(exc))
            # 稠密通道失败时仍尝试独立的稀疏通道。

        sparse = query_vector.get("sparse") or {}
        sparse_ready = False
        if settings.milvus_hybrid and sparse:
            try:
                sparse_ready = self._ensure_collection(len(query_vector["dense"]), need_sparse=False)
            except Exception as exc:
                logger.warning("Milvus 集合结构探测失败，仅使用稠密路：%s", safe_str(exc))
        if sparse_ready:
            try:
                routes["sparse"] = self._search_field(
                    client,
                    data=[{int(k): float(v) for k, v in sparse.items()}],
                    anns_field=SPARSE_FIELD,
                    limit=top_k,
                    filt=filt,
                    metric="IP",
                )
            except Exception as exc:
                # 稀疏路失败不影响稠密路结果，只记录告警
                logger.warning("Milvus 稀疏检索失败，仅使用稠密路：%s", safe_str(exc))

        for name, hits in routes.items():
            hits.sort(key=lambda x: x.score, reverse=True)
        return routes

    def search(
        self,
        db: Session,
        query: str,
        top_k: int = 20,
        kb_ids: list[str] | None = None,
    ) -> list[ScoredChunk]:
        """单接口入口：多路召回后按 RRF 融合，供未走 search_routes 的调用方使用。"""
        routes = self.search_routes(db=db, query=query, top_k=top_k, kb_ids=kb_ids)
        if not routes:
            return []
        from app.services.rerank import reciprocal_rank_fusion

        groups = [
            ([{"chunk_id": item.chunk_id, "score": item.score} for item in hits], 1.0)
            for hits in routes.values()
        ]
        fused = reciprocal_rank_fusion(groups, k=settings.rrf_k, max_results=top_k)
        return [ScoredChunk(chunk_id=str(doc["chunk_id"]), score=float(doc["rrf_score"])) for doc in fused]

    def rebuild_from_db(self, db: Session) -> int:
        """从业务库切片重建 Milvus 索引（复用同一套 Embedding，含稀疏向量）。"""
        profile = profiles.active(db)
        if self.collection != profile.collection or (self.profile and self.profile != profile):
            raise ValueError("禁止向非当前绑定集合回填，请使用向量库管理的影子重建")
        profiles.note_write(db, profile)
        chunks = db.scalars(select(Chunk).join(Document).where(published_chunk())).all()
        total = 0
        batch_size = embedding_batch(db)
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start:start + batch_size]
            embeddings = profiles.docs(profile, [c.search_text or c.content for c in batch], generate_embeddings)
            if not embeddings:
                logger.warning("Embedding 不可用，重建索引跳过 %d 条", len(batch))
                continue
            sparse = embeddings.get("sparse") or []
            items = [
                {
                    "chunk_id": chunk.id,
                    "kb_id": chunk.kb_id,
                    DENSE_FIELD: embeddings["dense"][index],
                    SPARSE_FIELD: sparse[index] if index < len(sparse) else None,
                }
                for index, chunk in enumerate(batch)
            ]
            total += self.upsert(items)
        logger.info("Milvus 重建完成：%d 条", total)
        return total
