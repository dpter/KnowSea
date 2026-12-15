"""人工修改切片正文：业务库是事实来源，改完再同步向量库里的那一条向量。

只改这一片，不触发整篇文档重新入库；文档下次重新入库（重试 / 重新上传）时，
切片会按解析结果重建，人工修改随之被覆盖。
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError
from app.db.models import Chunk, Document
from app.integrations.vectorstores import get_vector_store
from app.lm.embedding import generate_embeddings
from app.services import profiles
from app.services.chunk_quality import build_search_text, score_chunk

logger = logging.getLogger("knowsea.chunk_edit")


def _embed(chunk: Chunk, profile) -> dict:
    """为单个切片生成与入库时同结构的向量记录；模型没有返回有效向量时抛 ValueError。"""
    result = profiles.docs(profile, [chunk.search_text or chunk.content], generate_embeddings)
    dense = result.get("dense") if result else None
    if not dense or len(dense) != 1 or len(dense[0]) != profile.dimension or not all(
        math.isfinite(v) for v in dense[0]
    ) or not any(dense[0]):
        raise ValueError("向量模型没有返回有效向量")
    item: dict = {"chunk_id": chunk.id, "kb_id": chunk.kb_id, "dense_vector": dense[0]}
    sparse = (result.get("sparse") or []) if result else []
    if settings.milvus_hybrid and (len(sparse) != 1 or not sparse[0] or not all(map(math.isfinite, sparse[0].values()))):
        raise ValueError("混合检索需要有效的稀疏向量")
    if sparse:
        item["sparse_vector"] = sparse[0]
    return item


def update_chunk(db: Session, chunk: Chunk, document: Document, content: str,
                 operator: str | None) -> Chunk:
    """修改正文并重新向量化。

    返回的切片 vector_status 为 failed 时表示正文已保存、但向量没有更新成功，
    此时该切片不参与检索，需要重新保存一次。
    """
    if document.active_job_id:
        raise ConflictError("文档正在重新处理，处理完成后才能编辑切片", code="DOCUMENT_JOB_ACTIVE")
    if chunk.vector_status != "ready" or (
        document.active_revision and chunk.ingest_revision != document.active_revision
    ):
        raise ConflictError("只有已发布的切片才能编辑", code="CHUNK_NOT_PUBLISHED")

    body = content.strip()
    chunk.content = body
    chunk.search_text = build_search_text(document.title, chunk.section_path, chunk.retrieval_note, body)
    chunk.quality_score = score_chunk(body, chunk.section_path, chunk.retrieval_note)
    chunk.edited_by = operator or "anonymous"
    chunk.edited_at = datetime.now(timezone.utc).replace(tzinfo=None)
    profiles.note_write(db)
    chunk.vector_status = "pending"
    db.commit()

    if settings.vector_store == "milvus":
        try:
            profile = profiles.active(db)
            db.commit()
            written = get_vector_store(profile).upsert([_embed(chunk, profile)])
            profiles.note_write(db, profile)
            if written != 1:
                raise RuntimeError("向量库未确认写入")
        except Exception as exc:
            # 正文已经保存；向量还是旧的，继续参与检索会按旧内容被召回，所以先下线这一片
            logger.warning("切片 %s 重新向量化失败：%s", chunk.id, type(exc).__name__)
            chunk.vector_status = "failed"
            db.commit()
            return chunk
        chunk.embedding_model = profile.name[:64]
    chunk.vector_status = "ready"
    db.commit()
    logger.info("切片 %s 已由 %s 修改并重新向量化", chunk.id, chunk.edited_by)
    return chunk
