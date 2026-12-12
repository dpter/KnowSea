"""知识库、文档、切片、处理任务接口。

这一层只做参数校验、调用模型和服务，业务逻辑尽量留在 services/。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import Chunk, Document, IngestJob, KnowledgeBase
from app.schemas.common import Page
from app.schemas.knowledge import (
    ChunkOut,
    DocumentCreate,
    DocumentOut,
    DocumentUpdate,
    JobOut,
    KnowledgeBaseCreate,
    KnowledgeBaseOut,
    KnowledgeBaseUpdate,
)

kb_router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])
doc_router = APIRouter(prefix="/documents", tags=["documents"])
job_router = APIRouter(prefix="/jobs", tags=["jobs"])


# ---------- 知识库 ----------

@kb_router.get("", response_model=Page[KnowledgeBaseOut], summary="知识库列表")
def list_kb(
    keyword: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(KnowledgeBase)
    if keyword:
        stmt = stmt.where(KnowledgeBase.name.contains(keyword))
    total = len(db.scalars(stmt).all())
    items = db.scalars(stmt.offset((page - 1) * size).limit(size)).all()
    return Page(items=[KnowledgeBaseOut.model_validate(i) for i in items],
                total=total, page=page, size=size)


@kb_router.post("", response_model=KnowledgeBaseOut, status_code=201, summary="新建知识库")
def create_kb(payload: KnowledgeBaseCreate, db: Session = Depends(get_db)):
    kb_id = payload.id or new_id("kb")
    if db.get(KnowledgeBase, kb_id):
        raise ConflictError(f"知识库 ID 已存在：{kb_id}", code="KB_ID_EXISTS")
    kb = KnowledgeBase(id=kb_id, status="active", **payload.model_dump(exclude={"id"}))
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return KnowledgeBaseOut.model_validate(kb)


@kb_router.get("/{kb_id}", response_model=KnowledgeBaseOut, summary="知识库详情")
def get_kb(kb_id: str, db: Session = Depends(get_db)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    return KnowledgeBaseOut.model_validate(kb)


@kb_router.patch("/{kb_id}", response_model=KnowledgeBaseOut, summary="更新知识库")
def update_kb(kb_id: str, payload: KnowledgeBaseUpdate, db: Session = Depends(get_db)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(kb, key, value)
    db.commit()
    db.refresh(kb)
    return KnowledgeBaseOut.model_validate(kb)


@kb_router.get("/{kb_id}/documents", response_model=Page[DocumentOut], summary="知识库下文档列表")
def list_documents(
    kb_id: str,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    if not db.get(KnowledgeBase, kb_id):
        raise NotFoundError("knowledge_base", kb_id)
    stmt = select(Document).where(Document.kb_id == kb_id)
    items = db.scalars(stmt.offset((page - 1) * size).limit(size)).all()
    total = db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id))
    return Page(items=[DocumentOut.model_validate(i) for i in items],
                total=total or 0, page=page, size=size)


@kb_router.post("/{kb_id}/documents", response_model=DocumentOut, status_code=201,
                summary="登记文档（不解析，仅创建记录与任务）")
def create_document(kb_id: str, payload: DocumentCreate, db: Session = Depends(get_db)):
    if not db.get(KnowledgeBase, kb_id):
        raise NotFoundError("knowledge_base", kb_id)
    doc_id = payload.id or new_id("doc")
    if db.get(Document, doc_id):
        raise ConflictError(f"文档 ID 已存在：{doc_id}", code="DOCUMENT_ID_EXISTS")

    doc = Document(id=doc_id, kb_id=kb_id, status="uploaded",
                   **payload.model_dump(exclude={"id", "kb_id"}))
    db.add(doc)
    db.add(IngestJob(id=new_id("job"), document_id=doc_id, stage="queued",
                     status="queued", operator=payload.uploader))
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


# ---------- 文档 ----------

@doc_router.get("/{document_id}", response_model=DocumentOut, summary="文档详情")
def get_document(document_id: str, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    return DocumentOut.model_validate(doc)


@doc_router.patch("/{document_id}", response_model=DocumentOut, summary="更新文档元数据")
def update_document(document_id: str, payload: DocumentUpdate, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(doc, key, value)
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


@doc_router.get("/{document_id}/chunks", response_model=list[ChunkOut], summary="文档切片")
def list_chunks(document_id: str, db: Session = Depends(get_db)):
    if not db.get(Document, document_id):
        raise NotFoundError("document", document_id)
    chunks = db.scalars(select(Chunk).where(Chunk.document_id == document_id)).all()
    return [ChunkOut.model_validate(c) for c in chunks]


@doc_router.post("/{document_id}/retry", response_model=JobOut, summary="重新处理文档")
def retry_document(document_id: str, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    job = IngestJob(id=new_id("job"), document_id=document_id, stage="queued",
                    status="queued", attempt=1, operator="admin")
    db.add(job)
    doc.status = "reprocessing"
    db.commit()
    db.refresh(job)
    return JobOut.model_validate(job)


# ---------- 任务 ----------

@job_router.get("/{job_id}", response_model=JobOut, summary="任务状态")
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    return JobOut.model_validate(job)


@job_router.post("/{job_id}/retry", response_model=JobOut, summary="失败任务重试")
def retry_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    if job.status not in ("failed", "cancelled"):
        raise ConflictError("只有失败或已取消的任务可以重试", code="JOB_NOT_RETRYABLE")
    job.attempt += 1
    job.status = "queued"
    job.stage = "queued"
    job.error_code = None
    job.error_message = None
    db.commit()
    db.refresh(job)
    return JobOut.model_validate(job)
