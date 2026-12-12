"""知识库、文档、切片、处理任务接口。

这一层只做参数校验、调用模型和服务，业务逻辑尽量留在 services/。
"""

import logging
from pathlib import PurePosixPath
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import Chunk, Document, IngestJob, KnowledgeBase
from app.db.publication import published_chunk
from app.import_process.source import BUFFER_SIZE, managed_path, stage_upload, supported_suffixes
from app.schemas.common import Page
from app.schemas.knowledge import (
    ChunkOut,
    DocumentCreate,
    DocumentOut,
    DocumentUpdate,
    DocumentUploadResponse,
    DocumentUploadResult,
    JobOut,
    KnowledgeBaseCreate,
    KnowledgeBaseOut,
    KnowledgeBaseUpdate,
)
from app.services.ingest import enqueue, process_document

kb_router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])
doc_router = APIRouter(prefix="/documents", tags=["documents"])
job_router = APIRouter(prefix="/jobs", tags=["jobs"])

logger = logging.getLogger("knowsea.knowledge")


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


@kb_router.get("/upload-capabilities", summary="当前上传格式和限制")
def upload_capabilities():
    return {"extensions": sorted(supported_suffixes()), "max_file_mb": settings.max_upload_mb,
            "max_batch_mb": settings.max_upload_batch_mb, "max_files": settings.max_upload_files}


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
                summary="仅登记文档元数据，不创建解析任务")
def create_document(kb_id: str, payload: DocumentCreate, db: Session = Depends(get_db)):
    if not db.get(KnowledgeBase, kb_id):
        raise NotFoundError("knowledge_base", kb_id)
    doc_id = payload.id or new_id("doc")
    if db.get(Document, doc_id):
        raise ConflictError(f"文档 ID 已存在：{doc_id}", code="DOCUMENT_ID_EXISTS")

    doc = Document(id=doc_id, kb_id=kb_id, status="uploaded",
                   **payload.model_dump(exclude={"id", "kb_id"}))
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


@kb_router.post("/{kb_id}/documents/upload", response_model=DocumentUploadResponse, status_code=202,
                summary="批量上传并逐文件提交入库任务")
def upload_documents(
    kb_id: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    tags: Optional[str] = Form(None, max_length=2048),
    uploader: Optional[str] = Form(None, max_length=64),
    security_level: str = Form("内部", max_length=32),
    department: Optional[str] = Form(None, max_length=64),
    version: str = Form("V1.0", max_length=32),
    valid_to: Optional[str] = Form(None, max_length=16),
    db: Session = Depends(get_db),
):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    if kb.status != "active":
        raise ConflictError("知识库未启用", code="KB_NOT_ACTIVE")
    if len(files) > settings.max_upload_files:
        raise BadRequestError("超过单批文件数限制", code="TOO_MANY_FILES")
    batch_limit = settings.max_upload_batch_mb * BUFFER_SIZE
    if sum(file.size or 0 for file in files) > batch_limit:
        raise BadRequestError("超过单批上传体积限制", code="BATCH_TOO_LARGE")

    tag_list = [tag.strip() for tag in (tags or "").split(",") if tag.strip()]
    results: list[DocumentUploadResult] = []
    remaining = batch_limit

    def find_duplicate(digest: str) -> Document | None:
        # managed_hash has a DB constraint; also recognize old successful uploads.
        managed = db.scalar(select(Document).where(Document.kb_id == kb_id, Document.managed_hash == digest))
        return managed or db.scalar(select(Document).where(Document.kb_id == kb_id,
            Document.content_hash == digest, Document.status == "ready").order_by(Document.created_at.desc()).limit(1))

    def duplicate(filename: str, doc: Document) -> DocumentUploadResult:
        last = db.scalar(select(IngestJob).where(IngestJob.document_id == doc.id)
                         .order_by(IngestJob.created_at.desc(), IngestJob.id.desc()).limit(1))
        return DocumentUploadResult(filename=filename, status="duplicate", document_id=doc.id,
            job_id=doc.active_job_id or (last.id if doc.status == "failed" and last else None),
            content_hash=doc.content_hash, message="同一知识库已存在相同内容的文件")

    for file in files:
        filename = PurePosixPath((file.filename or "").replace(chr(92), "/")).name
        path = None
        committed = False
        try:
            if not filename or len(filename) > 255 or any(ord(ch) < 32 for ch in filename):
                raise BadRequestError("文件名无效或过长", code="INVALID_FILENAME")
            document_id = new_id("doc", 32)
            path, digest, size = stage_upload(file.file, filename, document_id,
                min(remaining, settings.max_upload_mb * BUFFER_SIZE))
            remaining -= size
            existing = find_duplicate(digest)
            if existing:
                results.append(duplicate(filename, existing))
                db.rollback()
                continue
            doc = Document(id=document_id, kb_id=kb_id, title=filename, source_type="upload",
                source_uri=str(path), version=version, valid_to=valid_to, status="uploaded",
                department=department, security_level=security_level, tags=tag_list, uploader=uploader,
                content_hash=digest, managed_hash=digest, chunk_count=0)
            db.add(doc)
            try:
                job = enqueue(db, doc, uploader)
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = find_duplicate(digest)
                if existing:
                    results.append(duplicate(filename, existing))
                    db.rollback()
                    continue
                raise
            committed = True
            background_tasks.add_task(process_document, job.id, doc.id)
            results.append(DocumentUploadResult(filename=filename, status="created", document_id=doc.id,
                job_id=job.id, content_hash=digest, message="已接收，等待异步处理"))
        except BadRequestError as exc:
            db.rollback()
            results.append(DocumentUploadResult(filename=filename, status="rejected",
                                                error_code=exc.code, message=exc.message))
        except Exception as exc:
            db.rollback()
            logger.error("保存上传失败：%s", type(exc).__name__)
            results.append(DocumentUploadResult(filename=filename, status="failed",
                                                error_code="UPLOAD_FAILED", message="保存原件或创建任务失败"))
        finally:
            if path is not None and not committed:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("未能清理未提交的上传原件")
    counts = {status: sum(result.status == status for result in results)
              for status in ("created", "duplicate", "rejected", "failed")}
    return DocumentUploadResponse(total=len(results), created=counts["created"], duplicated=counts["duplicate"],
                                  rejected=counts["rejected"], failed=counts["failed"], items=results)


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
    chunks = db.scalars(select(Chunk).join(Document).where(Chunk.document_id == document_id, published_chunk())
                        .order_by(Chunk.block_order, Chunk.id)).all()
    return [ChunkOut.model_validate(c) for c in chunks]


@doc_router.get("/{document_id}/jobs/latest", response_model=JobOut | None, summary="文档最新入库任务")
def latest_document_job(document_id: str, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    if doc.active_job_id:
        job = db.get(IngestJob, doc.active_job_id)
        if job and job.document_id == document_id:
            return JobOut.model_validate(job)
    job = db.scalar(select(IngestJob).where(IngestJob.document_id == document_id)
                    .order_by(IngestJob.updated_at.desc(), IngestJob.created_at.desc(), IngestJob.id.desc()).limit(1))
    return JobOut.model_validate(job) if job else None


@doc_router.post("/{document_id}/retry", response_model=JobOut, summary="重新处理文档")
def retry_document(
    document_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    managed_path(doc)
    job = enqueue(db, doc, doc.uploader)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(process_document, job.id, document_id)
    return JobOut.model_validate(job)


# ---------- 任务 ----------

@job_router.get("/{job_id}", response_model=JobOut, summary="任务状态")
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    return JobOut.model_validate(job)


@job_router.post("/{job_id}/retry", response_model=JobOut, summary="失败任务重试")
def retry_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    if job.status not in ("failed", "cancelled"):
        raise ConflictError("只有失败或已取消的任务可以重试", code="JOB_NOT_RETRYABLE")
    if not job.document_id:
        raise ConflictError("任务未关联文档，无法重试", code="JOB_NO_DOCUMENT")
    doc = db.get(Document, job.document_id)
    if doc is None:
        raise NotFoundError("document", job.document_id)
    managed_path(doc)
    enqueue(db, doc, job.operator, job=job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(process_document, job.id, job.document_id)
    return JobOut.model_validate(job)
