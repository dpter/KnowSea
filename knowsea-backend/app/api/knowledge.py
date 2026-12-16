"""知识库、文档、切片、处理任务接口。

这一层只做参数校验、调用模型和服务，业务逻辑尽量留在 services/。
"""

import logging
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Literal, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_scope
from app.clients.minio_client import read_object_from_minio
from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import (
    Chunk,
    Document,
    DocumentPolicy,
    IngestJob,
    KnowledgeBase,
    ResourceGrant,
    UploadHead,
    UploadVersion,
)
from app.db.publication import check_connector_target, published_chunk, upload_head, version_ids
from app.import_process.source import (
    BUFFER_SIZE,
    managed_path,
    restore_source,
    stage_upload,
    supported_suffixes,
)
from app.schemas.common import Page
from app.schemas.knowledge import (
    ChunkOut,
    ChunkUpdate,
    DocumentCreate,
    DocumentOut,
    DocumentUpdate,
    DocumentUploadResponse,
    DocumentUploadResult,
    JobOut,
    KnowledgeBaseCreate,
    KnowledgeBaseListItem,
    KnowledgeBaseOut,
    KnowledgeBaseUpdate,
    RecentUploadOut,
)
from app.services.access import (
    LEVELS,
    MINIMUM,
    conditions,
    event,
    limited,
    operational_kbs,
    published_document,
    require,
    visibility_labels,
)
from app.services.chunk_edit import retry_vector, update_chunk
from app.services.ingest import enqueue, process_document

kb_router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])
doc_router = APIRouter(prefix="/documents", tags=["documents"])
job_router = APIRouter(prefix="/jobs", tags=["jobs"])
# 静态路径必须在 doc_router 的 /{document_id} 之前注册，否则会被动态路由吃掉
chunk_router = APIRouter(prefix="/documents", tags=["documents"])
# /jobs/list 必须在 job_router 的 /{job_id} 之前注册
job_list_router = APIRouter(prefix="/jobs", tags=["jobs"])

logger = logging.getLogger("knowsea.knowledge")


# ---------- 权限 ----------

def _assert_kb(scope: AccessScope, kb_id: str) -> None:
    """知识库级访问控制：不在可见范围内一律 403，不泄露内容是否存在。"""
    if scope.is_admin or scope.kb_ids is None:
        return
    if kb_id not in set(scope.kb_ids):
        raise ForbiddenError(f"无权访问知识库：{kb_id}")


def _assert_level(scope: AccessScope, document: Document) -> None:
    if scope.is_admin or scope.security_levels is None:
        return
    if document.security_level not in set(scope.security_levels):
        raise ForbiddenError(f"无权访问 {document.security_level} 密级文档")


def _load_document(db: Session, scope: AccessScope, document_id: str) -> Document:
    doc = db.get(Document, document_id)
    if not doc:
        raise NotFoundError("document", document_id)
    if doc.status == "deleted":
        raise NotFoundError("document", document_id)
    _assert_kb(scope, doc.kb_id)
    require(scope, 'read', doc.kb_id)
    _assert_level(scope, doc)
    if 'tiers' in scope.extra and not db.scalar(select(Document.id).where(Document.id==doc.id,*conditions(scope))):
        raise ForbiddenError('文档访问受限')
    return doc


def _apply_scope(stmt, scope: AccessScope, kb_column=Document.kb_id):
    if kb_column is Chunk.kb_id:
        stmt = stmt.where(Chunk.kb_id == Document.kb_id)
        if 'tiers' in scope.extra:
            operators = operational_kbs(scope, scope.kb_ids)
            stmt = stmt.where(or_(Document.kb_id.in_(operators), published_chunk()))
    return stmt.where(Document.status != "deleted", *conditions(scope))


def _upload_rights(scope, kb_id, level):
    require(scope, 'edit', kb_id)
    if level not in LEVELS or (scope.security_levels is not None and level not in scope.security_levels):
        raise ForbiddenError('无权设置此密级')


def _count(db: Session, stmt) -> int:
    """分页总数走 COUNT 子查询。

    不要写成 len(db.scalars(stmt).all())：那会把当前过滤条件下的整表实体
    （切片还带两个 Text 字段）全部物化出来，只为取一个数。
    """
    return db.scalar(select(func.count()).select_from(stmt.subquery())) or 0


def _chunk_out(chunk: Chunk) -> ChunkOut:
    """切片输出附带图片访问地址，图片一律经接口读取，不暴露对象存储。"""
    out = ChunkOut.model_validate(chunk)
    images = []
    for item in chunk.image_refs or []:
        if isinstance(item, dict) and item.get("name"):
            images.append(f"{settings.api_prefix}/documents/{chunk.document_id}/images/{item['name']}")
    return out.model_copy(update={"images": images})


# ---------- 知识库 ----------

@kb_router.get("", response_model=Page[KnowledgeBaseListItem], summary="知识库列表")
def list_kb(
    keyword: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    active_only: bool = False,
    action: str | None = None,
    include_counts: bool = Query(False, description="附带可见文档数和已发布切片数"),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    if action in MINIMUM:
        scope = limited(scope,action)
    stmt = select(KnowledgeBase)
    if active_only:
        stmt = stmt.where(KnowledgeBase.status == "active")
    if keyword and (term := keyword.strip()):
        stmt = stmt.where(or_(KnowledgeBase.name.contains(term, autoescape=True),
                              KnowledgeBase.domain.contains(term, autoescape=True)))
    if not scope.is_admin and scope.kb_ids is not None:
        stmt = stmt.where(KnowledgeBase.id.in_(scope.kb_ids or [""]))
    total = _count(db, stmt)
    items = db.scalars(stmt.order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
                       .offset((page - 1) * size).limit(size)).all()
    document_counts: dict[str, int] = {}
    chunk_counts: dict[str, int] = {}
    if include_counts and items:
        kb_ids = [kb.id for kb in items]
        # 只聚合本页的库，不读取文档实体或切片正文，且不受文档分页上限影响。
        documents = _apply_scope(select(Document.kb_id, func.count(Document.id)).where(
            Document.kb_id.in_(kb_ids),
        ), scope).group_by(Document.kb_id)
        chunks = _apply_scope(select(Document.kb_id, func.count(Chunk.id)).select_from(Document)
            .join(Chunk, Chunk.document_id == Document.id).where(
                Document.kb_id.in_(kb_ids), published_chunk(),
            ), scope).group_by(Document.kb_id)
        document_counts = {kb_id: count for kb_id, count in db.execute(documents)}
        chunk_counts = {kb_id: count for kb_id, count in db.execute(chunks)}
    labels = visibility_labels(db,scope,[kb.id for kb in items])
    return Page(items=[KnowledgeBaseListItem.model_validate(kb).model_copy(update={
        'visibility':labels.get(kb.id,kb.visibility),
        "document_count": document_counts.get(kb.id, 0),
        "published_chunk_count": chunk_counts.get(kb.id, 0),
    } if include_counts else {'visibility':labels.get(kb.id,kb.visibility)}) for kb in items], total=total, page=page, size=size)


@kb_router.post("", response_model=KnowledgeBaseOut, status_code=201, summary="新建知识库")
def create_kb(
    payload: KnowledgeBaseCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    require(scope, 'create')
    kb_id = payload.id or new_id("kb")
    if db.get(KnowledgeBase, kb_id):
        raise ConflictError(f"知识库 ID 已存在：{kb_id}", code="KB_ID_EXISTS")
    data = payload.model_dump(exclude={"id"})
    if not scope.is_admin or not data.get("owner"):
        data["owner"] = scope.username or None
    kb = KnowledgeBase(id=kb_id, status="active", **data)
    db.add(kb)
    if 'tiers' in scope.extra:
        db.add(ResourceGrant(id=new_id('grant'), kb_id=kb_id, principal='user:'+scope.user_id, tier='owner'))
    event(db,scope.user_id,'kb.create',kb_id)
    db.commit()
    db.refresh(kb)
    label = visibility_labels(db,scope,[kb.id]).get(kb.id,kb.visibility)
    return KnowledgeBaseOut.model_validate(kb).model_copy(update={'visibility':label})


@kb_router.get("/upload-capabilities", summary="当前上传格式和限制")
def upload_capabilities():
    return {"extensions": sorted(supported_suffixes()), "max_file_mb": settings.max_upload_mb,
            "max_batch_mb": settings.max_upload_batch_mb, "max_files": settings.max_upload_files}


@kb_router.get("/{kb_id}", response_model=KnowledgeBaseOut, summary="知识库详情")
def get_kb(
    kb_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    _assert_kb(scope, kb_id)
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    label = visibility_labels(db,scope,[kb.id]).get(kb.id,kb.visibility)
    return KnowledgeBaseOut.model_validate(kb).model_copy(update={'visibility':label})


@kb_router.patch("/{kb_id}", response_model=KnowledgeBaseOut, summary="更新知识库")
def update_kb(
    kb_id: str,
    payload: KnowledgeBaseUpdate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    require(scope, 'manage', kb_id)
    if payload.status is not None:
        require(scope, 'owner', kb_id)
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(kb, key, value)
    event(db,scope.user_id,'kb.update',kb_id)
    db.commit()
    db.refresh(kb)
    label = visibility_labels(db,scope,[kb.id]).get(kb.id,kb.visibility)
    return KnowledgeBaseOut.model_validate(kb).model_copy(update={'visibility':label})


@kb_router.get("/{kb_id}/documents", response_model=Page[DocumentOut], summary="知识库下文档列表")
def list_documents(
    kb_id: str,
    published_only: bool = False,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    _assert_kb(scope, kb_id)
    if not db.get(KnowledgeBase, kb_id):
        raise NotFoundError("knowledge_base", kb_id)
    stmt = select(Document).where(Document.kb_id == kb_id)
    require(scope,'read',kb_id)
    if published_only:
        stmt = stmt.where(published_document())
    stmt = _apply_scope(stmt, scope)
    items = db.scalars(stmt.offset((page - 1) * size).limit(size)).all()
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    return Page(items=[DocumentOut.model_validate(i) for i in items],
                total=total or 0, page=page, size=size)


@kb_router.post("/{kb_id}/documents", response_model=DocumentOut, status_code=201,
                summary="仅登记文档元数据，不创建解析任务")
def create_document(
    kb_id: str,
    payload: DocumentCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    _assert_kb(scope, kb_id)
    if not db.get(KnowledgeBase, kb_id):
        raise NotFoundError("knowledge_base", kb_id)
    _upload_rights(scope,kb_id,payload.security_level)
    doc_id = payload.id or new_id("doc")
    if db.get(Document, doc_id):
        raise ConflictError(f"文档 ID 已存在：{doc_id}", code="DOCUMENT_ID_EXISTS")

    doc = Document(id=doc_id, kb_id=kb_id, status="uploaded",
                   **payload.model_dump(exclude={"id", "kb_id"}))
    db.add(doc)
    event(db,scope.user_id,'document.create',doc_id)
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
    restricted_to: list[str] | None = Form(None),
    security_level: str = Form("内部", max_length=32),
    department: Optional[str] = Form(None, max_length=64),
    version: str = Form("V1.0", max_length=32),
    valid_to: Optional[str] = Form(None, max_length=16),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    _assert_kb(scope, kb_id)
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    if kb.status != "active":
        raise ConflictError("知识库未启用", code="KB_NOT_ACTIVE")
    _upload_rights(scope,kb_id,security_level)
    if restricted_to:
        from app.api.access import validate_principal
        require(scope, 'manage', kb_id)
        for key in restricted_to:
            validate_principal(db,key)
        if not scope.is_admin and not scope.extra['principals'].intersection(restricted_to):
            raise BadRequestError('请保留自己的文档访问权限')
    # 上传人取认证态，不信任表单里传来的 uploader
    uploader = scope.username or uploader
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
        if doc.id in scope.extra.get('blocked',set()) or (scope.security_levels is not None and doc.security_level not in scope.security_levels):
            return DocumentUploadResult(filename=filename, status='duplicate', message='文件重复，未导入')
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
                content_hash=digest, managed_hash=digest, file_size=size, chunk_count=0)
            db.add(doc)
            if restricted_to:
                db.add(DocumentPolicy(document_id=doc.id, principals=restricted_to))
            event(db,scope.user_id,'document.upload',doc.id,kb_id=kb_id)
            try:
                job = enqueue(db, doc, uploader, actor=scope,action='edit')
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

@doc_router.get("/recent", response_model=list[RecentUploadOut], summary="最近上传记录")
def recent_uploads(
    kb_id: Optional[str] = Query(None, description="不传表示全部可见知识库"),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """按上传时间倒序返回文档及其最新任务状态。

    文档列表接口面向管理，没有保证顺序；页面上的"最近上传"必须使用这个接口，
    否则取到的是数据库物理顺序，会随重试和元数据更新漂移。
    """
    stmt = select(Document, KnowledgeBase.name).join(KnowledgeBase, Document.kb_id == KnowledgeBase.id)
    if kb_id:
        _assert_kb(scope, kb_id)
        stmt = stmt.where(Document.kb_id == kb_id)
    stmt = _apply_scope(stmt, scope)

    rows = db.execute(
        stmt.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit)
    ).all()
    if not rows:
        return []

    # 一次查出这些文档的最新任务，避免逐行查询
    doc_ids = [document.id for document, _ in rows]
    jobs: dict[str, IngestJob] = {}
    for job in db.scalars(select(IngestJob).where(IngestJob.document_id.in_(doc_ids))
                          .order_by(IngestJob.created_at.desc(), IngestJob.id.desc())).all():
        jobs.setdefault(job.document_id, job)

    result = []
    for document, kb_name in rows:
        job = jobs.get(document.id)
        result.append(RecentUploadOut(
            id=document.id, kb_id=document.kb_id, kb_name=kb_name,
            title=document.title, file_size=document.file_size or 0,
            content_hash=document.content_hash, status=document.status,
            chunk_count=document.chunk_count, uploader=document.uploader,
            created_at=document.created_at, updated_at=document.updated_at,
            job_id=job.id if job else None,
            job_status=job.status if job else None,
            job_stage=job.stage if job else None,
            job_error_code=job.error_code if job else None,
            job_error_message=job.error_message if job else None,
            job_attempt=job.attempt if job else 0,
        ))
    return result


@doc_router.get("/{document_id}", response_model=DocumentOut, summary="文档详情")
def get_document(
    document_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    doc = _load_document(db,scope,document_id)
    result = DocumentOut.model_validate(doc)
    event(db,scope.user_id,'document.read',doc.id)
    db.commit()
    return result


def _family(db, doc):
    if doc.source_type == "connector" and doc.origin_uri:
        return and_(Document.kb_id == doc.kb_id, Document.source_type == "connector",
                    Document.origin_uri == doc.origin_uri)
    link = db.get(UploadVersion, doc.id)
    return Document.id.in_(version_ids(link.series_id)) if link else Document.id == doc.id


def _locked_versions(db, doc):
    rows = db.scalars(select(Document).where(_family(db, doc)).order_by(Document.id)
                      .with_for_update().execution_options(populate_existing=True)).all()
    if any(d.active_job_id for d in rows) or doc.status == "deleted":
        raise ConflictError("文档已删除或有版本正在处理，请刷新后再试")
    return rows


def _transition(db, scope, doc, status):
    if status not in ("inactive", "ready", "deleted"):
        raise BadRequestError("无效的文档状态")
    head = upload_head(db, doc)
    versions = _locked_versions(db, doc)
    from app.services.profiles import note_write
    note_write(db)
    if status == "deleted":
        doc.managed_hash = None
        return
    if status == "inactive":
        if doc.status != "ready":
            raise ConflictError("仅生效文档可停用")
        return
    if doc.status != "inactive" or not db.scalar(select(Chunk.id).where(
            Chunk.document_id == doc.id, Chunk.vector_status == "ready",
            Chunk.ingest_revision == doc.active_revision).limit(1)):
        raise ConflictError("只有已完成索引的停用版本可启用")
    if head:
        head.target_id = doc.id
    elif doc.source_type == "connector":
        check_connector_target(db, doc)
    for old in versions:
        if old.id != doc.id and old.status == "ready":
            if not head:
                raise ConflictError("其他版本已生效，请通过来源同步换版")
            _load_document(db, scope, old.id)
            old.status = "inactive"


@doc_router.get("/{document_id}/source", summary="下载受管原件")
def document_source(document_id: str, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    doc = _load_document(db, scope, document_id)
    path = restore_source(doc)
    event(db, scope.user_id, 'document.download', doc.id)
    db.commit()
    return FileResponse(path, filename=doc.title, media_type="application/pdf" if path.suffix == ".pdf"
                        else "application/octet-stream", headers={"Cache-Control": "private, no-store"})


@doc_router.get("/{document_id}/versions", response_model=list[DocumentOut])
def document_versions(document_id: str, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    doc = _load_document(db, scope, document_id)
    from app.services.publications import managed
    reviewed = managed(db, doc.kb_id)
    versions = db.scalars(select(Document).where(_family(db, doc), Document.status != 'deleted', *conditions(scope))
                          .order_by(Document.created_at.desc(), Document.id.desc())).all()
    return [DocumentOut.model_validate(v).model_copy(update={'requires_review': reviewed}) for v in versions]


@doc_router.post("/{document_id}/versions", status_code=202, response_model=JobOut)
def upload_version(document_id: str, background_tasks: BackgroundTasks, file: UploadFile = File(...),
                   version: str = Form(..., max_length=32), db: Session = Depends(get_db),
                   scope: AccessScope = Depends(current_scope)):
    doc = _load_document(db, scope, document_id)
    require(scope, 'manage', doc.kb_id)
    _upload_rights(scope, doc.kb_id, doc.security_level)
    version = version.strip()
    if not version or doc.source_type != 'upload' or db.get(KnowledgeBase, doc.kb_id).status != 'active':
        raise BadRequestError("请为启用库的上传文档指定版本号")
    ident = new_id('doc', 32)
    filename = PurePosixPath((file.filename or '').replace(chr(92), '/')).name
    if not filename or len(filename) > 255 or any(ord(c) < 32 for c in filename):
        raise BadRequestError("文件名无效")
    path, digest, size = stage_upload(file.file, filename, ident, settings.max_upload_mb * BUFFER_SIZE)
    committed = False
    try:
        head = upload_head(db, doc)
        versions = _locked_versions(db, doc)
        if doc.status != 'ready' or any(d.version == version for d in versions):
            raise ConflictError("请从生效版本更新，并填写未使用的版本号")
        if not head:
            head = UploadHead(series_id=doc.id, target_id=ident)
            db.add_all([head, UploadVersion(document_id=doc.id, series_id=doc.id, label=doc.version)])
        head.target_id = ident
        candidate = Document(id=ident, kb_id=doc.kb_id, title=filename, version=version, source_type='upload',
                             source_uri=str(path), department=doc.department, security_level=doc.security_level,
                             valid_to=doc.valid_to, tags=doc.tags, uploader=scope.username, content_hash=digest,
                             managed_hash=digest, file_size=size, status='uploaded')
        db.add(candidate)
        db.flush()
        db.add(UploadVersion(document_id=ident, series_id=head.series_id, label=version))
        policy = db.get(DocumentPolicy, doc.id)
        if policy:
            db.add(DocumentPolicy(document_id=ident, principals=policy.principals))
        job = enqueue(db, candidate, scope.username, actor=scope, action='edit')
        event(db, scope.user_id, 'document.version', ident, previous=doc.id, version=version)
        db.commit()
        committed = True
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("文件内容或版本号重复，请刷新后重试") from exc
    finally:
        if not committed:
            path.unlink(missing_ok=True)
    background_tasks.add_task(process_document, job.id, ident)
    return job


@doc_router.patch("/{document_id}", response_model=DocumentOut, summary="更新文档元数据")
def update_document(
    document_id: str,
    payload: DocumentUpdate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    doc = _load_document(db, scope, document_id)
    require(scope, 'manage' if payload.status in ('deleted', 'ready') else 'edit', doc.kb_id)
    from app.services.publications import managed
    if managed(db, doc.kb_id) and {'status', 'version', 'title', 'valid_to'} & payload.model_fields_set:
        raise ConflictError('受控文档请通过上传新版、审核发布或撤回操作变更')
    if "status" in payload.model_fields_set:
        _transition(db, scope, doc, payload.status)
    if "version" in payload.model_fields_set and db.get(UploadVersion, doc.id):
        raise ConflictError("已有版本历史，请通过上传新版变更版本号")
    event(db,scope.user_id,'document.update',doc.id, status=payload.status)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(doc, key, value)
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


@doc_router.get("/{document_id}/chunks", response_model=list[ChunkOut], summary="文档切片")
def list_chunks(
    document_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    _load_document(db, scope, document_id)
    chunks = db.scalars(select(Chunk).join(Document).where(Chunk.document_id == document_id, published_chunk())
                        .order_by(Chunk.block_order, Chunk.id)).all()
    result = [_chunk_out(c) for c in chunks]
    event(db,scope.user_id,'document.preview',document_id)
    db.commit()
    return result


@doc_router.get("/{document_id}/images/{image_name}", summary="读取文档解析出的图片")
def get_document_image(
    document_id: str,
    image_name: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """按切片里登记的图片名返回字节。

    不接受任意对象路径：只能取该文档切片里记录过的图片，避免越权读取对象存储。
    """
    _load_document(db, scope, document_id)
    object_uri = ""
    refs_query = select(Chunk.image_refs).join(Document).where(Chunk.document_id == document_id)
    if 'tiers' in scope.extra:
        refs_query = refs_query.where(published_chunk())
    for refs in db.scalars(refs_query).all():
        for item in refs or []:
            if isinstance(item, dict) and item.get("name") == image_name:
                object_uri = str(item.get("object_uri") or "")
                break
        if object_uri:
            break
    if not object_uri:
        raise NotFoundError("image", image_name)
    try:
        payload = read_object_from_minio(object_uri)
    except Exception as exc:
        logger.warning("读取图片失败：%s", type(exc).__name__)
        raise NotFoundError("image", image_name)
    media_type = "image/png" if image_name.lower().endswith(".png") else "image/jpeg"
    return Response(content=payload, media_type=media_type,
                    headers={"Cache-Control": "private, no-store"})


@doc_router.get("/{document_id}/jobs/latest", response_model=JobOut | None, summary="文档最新入库任务")
def latest_document_job(
    document_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    doc = _load_document(db, scope, document_id)
    require(scope,'retry',doc.kb_id)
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
    scope: AccessScope = Depends(current_scope),
):
    doc = _load_document(db, scope, document_id)
    require(scope,'retry',doc.kb_id)
    event(db,scope.user_id,'job.retry',doc.id)
    managed_path(doc)
    job = enqueue(db, doc, scope.username, actor=scope)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(process_document, job.id, document_id)
    return JobOut.model_validate(job)


# ---------- 任务 ----------

@job_router.get("/{job_id}", response_model=JobOut, summary="任务状态")
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    if job.document_id:
        doc = _load_document(db, scope, job.document_id)
        require(scope, 'retry', doc.kb_id)
    elif not scope.is_admin:
        raise ForbiddenError()
    return JobOut.model_validate(job)


@job_router.post("/{job_id}/retry", response_model=JobOut, summary="失败任务重试")
def retry_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    job = db.get(IngestJob, job_id)
    if not job:
        raise NotFoundError("job", job_id)
    if job.status not in ("failed", "cancelled"):
        raise ConflictError("只有失败或已取消的任务可以重试", code="JOB_NOT_RETRYABLE")
    if not job.document_id:
        raise ConflictError("任务未关联文档，无法重试", code="JOB_NO_DOCUMENT")
    doc = _load_document(db, scope, job.document_id)
    require(scope,'retry',doc.kb_id)
    event(db,scope.user_id,'job.retry',doc.id)
    managed_path(doc)
    enqueue(db, doc, scope.username, job=job, actor=scope)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(process_document, job.id, job.document_id)
    return JobOut.model_validate(job)


# ---------- 全局切片管理 ----------

QualityIssue = Literal["all", "low_quality", "never_hit", "failed", "pending"]
_READY = Chunk.vector_status == "ready"
_ISSUES = {
    "low_quality": and_(_READY, Chunk.quality_score > 0, Chunk.quality_score < 0.5),
    "never_hit": and_(_READY, func.coalesce(Chunk.hit_count, 0) == 0),
    "failed": Chunk.vector_status == "failed",
    "pending": Chunk.vector_status == "pending",
}


def _chunk_query(stmt, scope, keyword, kb_id, document_id, governance):
    stmt = _apply_scope(stmt, scope, Chunk.kb_id)
    from app.db.platform_schema import platform_enabled
    if platform_enabled():
        from app.db.platform import Domain
        stmt = stmt.where(or_(Document.kb_id.not_in(select(Domain.kb_id)), published_chunk()))
    if governance:
        # 只治理有效文档的当前版本；向量失败的切片不参与召回，但必须能被修复。
        stmt = stmt.where(*conditions(scope, "chunk"), published_document(),
                          Chunk.ingest_revision.is_not_distinct_from(Document.active_revision))
    if keyword:
        stmt = stmt.where(Chunk.content.contains(keyword, autoescape=True))
    if kb_id:
        stmt = stmt.where(Chunk.kb_id == kb_id)
    if document_id:
        stmt = stmt.where(Chunk.document_id == document_id)
    return stmt


@chunk_router.get("/chunks", summary="全局切片列表")
def list_all_chunks(
    keyword: Optional[str] = None,
    kb_id: Optional[str] = None,
    document_id: Optional[str] = None,
    issue: QualityIssue | None = None,
    vector_status: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """跨文档查看切片；权限在 SQL 层下推，越权切片不会进入结果。"""
    stmt = select(Chunk, Document.title, KnowledgeBase.name).join(
        Document, Chunk.document_id == Document.id).join(
        KnowledgeBase, Chunk.kb_id == KnowledgeBase.id)

    stmt = _chunk_query(stmt, scope, keyword, kb_id, document_id, issue is not None)
    if issue and issue != "all":
        stmt = stmt.where(_ISSUES[issue])
    if vector_status:
        stmt = stmt.where(Chunk.vector_status == vector_status)

    total = _count(db, stmt)
    rows = db.execute(stmt.order_by(Chunk.created_at.desc(), Chunk.id)
                      .offset((page - 1) * size).limit(size)).all()
    items = []
    for chunk, doc_title, kb_name in rows:
        out = _chunk_out(chunk).model_dump()
        out["document_title"] = doc_title
        out["kb_name"] = kb_name
        items.append(out)
    return Page(items=items, total=total, page=page, size=size)


@chunk_router.patch("/chunks/{chunk_id}", response_model=ChunkOut, summary="人工修改切片正文")
def update_chunk_content(
    chunk_id: str,
    payload: ChunkUpdate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """改正文后重算质量分并只对这一片重新向量化；额外要求切片编辑权限。"""
    chunk = db.get(Chunk, chunk_id)
    if not chunk:
        raise NotFoundError("chunk", chunk_id)
    document = _load_document(db, scope, chunk.document_id)
    require(scope,'chunk',document.kb_id)
    updated = update_chunk(db, chunk, document, payload.content, scope)
    from app.services.publications import managed
    return _chunk_out(updated).model_copy(update={'pending_review': managed(db, document.kb_id)})


@chunk_router.post("/chunks/{chunk_id}/retry-vector", response_model=ChunkOut, summary="重试当前版本的失败向量")
def retry_chunk_vector(chunk_id: str, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    stmt = select(Chunk).join(Document).where(Chunk.id == chunk_id)
    chunk = db.scalar(_chunk_query(stmt, scope, None, None, None, True))
    if not chunk:
        raise NotFoundError("chunk", chunk_id)
    event(db, scope.user_id, "chunk.retry_vector", chunk.id)
    return _chunk_out(retry_vector(db, chunk))


@chunk_router.get("/chunks/stats", summary="切片统计")
def chunk_stats(
    governance: bool = False,
    keyword: str | None = None,
    kb_id: str | None = None,
    document_id: str | None = None,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    # 切片是最大的表（实测近 4000 行，每行还带 content / search_text 两个 Text 字段），
    # 统计必须走 SQL 条件聚合，不能把整表实体拉进内存再在 Python 里数
    stmt = select(
        func.count(Chunk.id),
        func.count(case((_READY, 1))),
        *(func.count(case((_ISSUES[key], 1))) for key in ("failed", "pending", "low_quality", "never_hit")),
        func.avg(case((_READY, Chunk.quality_score), else_=None)),
    ).select_from(Chunk).join(Document, Chunk.document_id == Document.id)
    stmt = _chunk_query(stmt, scope, keyword, kb_id, document_id, governance)
    total, ready_n, failed, pending, low_quality, never_hit, avg_quality = db.execute(stmt).one()
    return {
        "total": total or 0,
        "ready": ready_n or 0,
        "failed": failed or 0,
        "pending": pending or 0,
        "low_quality": low_quality or 0,
        "never_hit": never_hit or 0,
        "avg_quality": round(float(avg_quality), 3) if avg_quality is not None else 0.0,
    }


# ---------- 全局文档管理 ----------

@chunk_router.get("/manage", summary="全局文档列表")
def list_all_documents(
    keyword: Optional[str] = None,
    kb_id: Optional[str] = None,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """跨库文档列表；权限在 SQL 层下推，密级按用户可见范围过滤。"""
    stmt = select(Document, KnowledgeBase.name).join(
        KnowledgeBase, Document.kb_id == KnowledgeBase.id)
    stmt = _apply_scope(stmt, scope)
    if keyword:
        stmt = stmt.where(or_(Document.title.contains(keyword),
                              Document.uploader.contains(keyword)))
    if kb_id:
        stmt = stmt.where(Document.kb_id == kb_id)
    if status:
        stmt = stmt.where(Document.status == status)

    total = _count(db, stmt)
    rows = db.execute(stmt.order_by(Document.updated_at.desc(), Document.id)
                      .offset((page - 1) * size).limit(size)).all()
    items = []
    from app.db.platform import Domain
    from app.db.platform_schema import platform_enabled
    controlled = set(db.scalars(select(Domain.kb_id))) if platform_enabled() else set()
    for doc, kb_name in rows:
        out = DocumentOut.model_validate(doc).model_dump()
        out['requires_review'] = doc.kb_id in controlled
        out["kb_name"] = kb_name
        items.append(out)
    return Page(items=items, total=total, page=page, size=size)


@chunk_router.get("/manage/stats", summary="文档统计")
def document_stats(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    stmt = _apply_scope(select(Document), scope)
    rows = db.scalars(stmt).all()
    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=30)).isoformat()
    return {
        "total": len(rows),
        "ready": sum(1 for d in rows if d.status == "ready"),
        "draft": sum(1 for d in rows if d.status in ("uploaded", "parsed", "chunking")),
        "expiring": sum(1 for d in rows if d.valid_to and today <= d.valid_to <= soon),
        "expired": sum(1 for d in rows if d.valid_to and d.valid_to < today),
        "total_chunks": sum(d.chunk_count or 0 for d in rows),
    }


# ---------- 全局任务中心 ----------

@job_list_router.get("/list", summary="全局入库任务列表")
def list_jobs(
    status: Optional[str] = Query(None, description="queued/running/success/failed"),
    source_type: Optional[str] = Query(None, description="upload/connector"),
    kb_id: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    """跨文档任务列表；上传与业务系统来源都在这里，权限 SQL 层下推。"""
    stmt = (select(IngestJob, Document.title, Document.kb_id, KnowledgeBase.name)
            .outerjoin(Document, IngestJob.document_id == Document.id)
            .outerjoin(KnowledgeBase, Document.kb_id == KnowledgeBase.id))
    stmt = stmt.where(*conditions(scope,'retry'))
    if status:
        stmt = stmt.where(IngestJob.status == status)
    if source_type:
        stmt = stmt.where(IngestJob.source_type == source_type)
    if kb_id:
        stmt = stmt.where(Document.kb_id == kb_id)
    if keyword:
        stmt = stmt.where(or_(Document.title.contains(keyword), IngestJob.id.contains(keyword)))

    total = _count(db, stmt)
    rows = db.execute(stmt.order_by(IngestJob.created_at.desc(), IngestJob.id)
                      .offset((page - 1) * size).limit(size)).all()
    items = []
    for job, title, doc_kb, kb_name in rows:
        out = JobOut.model_validate(job).model_dump()
        out.update({"document_title": title or "", "kb_id": doc_kb or "",
                    "kb_name": kb_name or ""})
        items.append(out)
    return Page(items=items, total=total, page=page, size=size)


@job_list_router.get("/stats", summary="任务统计")
def job_stats(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    stmt = select(
        func.count(IngestJob.id),
        func.sum(case((IngestJob.status.in_(("queued", "running")), 1), else_=0)),
        func.sum(case((IngestJob.status == "success", 1), else_=0)),
        func.sum(case((IngestJob.status.in_(("failed", "cancelled")), 1), else_=0)),
        func.sum(case((IngestJob.source_type == "upload", 1), else_=0)),
        func.sum(case((IngestJob.source_type == "connector", 1), else_=0)),
        func.avg(func.coalesce(IngestJob.duration_ms, 0)),
    ).select_from(IngestJob).outerjoin(Document, IngestJob.document_id == Document.id)
    stmt = stmt.where(*conditions(scope,'retry'))
    total, running, success, failed, upload, connector, avg_ms = db.execute(stmt).one()
    return {
        "total": total or 0,
        "running": running or 0,
        "success": success or 0,
        "failed": failed or 0,
        "upload": upload or 0,
        "connector": connector or 0,
        "avg_duration_ms": int(avg_ms) if avg_ms is not None else 0,
    }


# ---------- 失败任务统计 ----------

# 源文档本身有问题，重试会重复失败，需要人工处理
_MANUAL_CODES = {
    "EMPTY_FILE", "INVALID_FILENAME", "INVALID_PDF", "INVALID_TEXT_ENCODING",
    "INVALID_SOURCE", "EMPTY_PARSE_RESULT", "PARSER_SECTION_EMPTY",
    "UNSUPPORTED_CAPABILITY", "INDEX_BACKEND_UNSUPPORTED",
}


@job_list_router.get("/failure-stats", summary="失败任务统计与重试建议")
def failure_stats(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    stmt = select(IngestJob).outerjoin(
        Document, IngestJob.document_id == Document.id).where(
        IngestJob.status.in_(("failed", "cancelled")))
    stmt = stmt.where(*conditions(scope,'retry'))
    jobs = db.scalars(stmt).all()

    by_code: dict[str, int] = {}
    manual = 0
    for job in jobs:
        code = job.error_code or "UNKNOWN"
        by_code[code] = by_code.get(code, 0) + 1
        if code in _MANUAL_CODES:
            manual += 1

    # 只数今天、且只在当前用户可见范围内重试过的任务：
    # 原来既全表扫描又完全不带权限条件，非管理员也能统计到全库
    day_start = datetime.combine(date.today(), datetime.min.time())
    retried_stmt = (select(func.count(IngestJob.id))
                    .select_from(IngestJob)
                    .outerjoin(Document, IngestJob.document_id == Document.id)
                    .where(IngestJob.attempt > 0, IngestJob.updated_at >= day_start))
    retried_stmt = retried_stmt.where(*conditions(scope,'retry'))
    retried_today = db.scalar(retried_stmt) or 0

    suggestions = [
        {"code": code, "count": count,
         "action": "manual" if code in _MANUAL_CODES else "retry"}
        for code, count in sorted(by_code.items(), key=lambda x: -x[1])
    ]
    return {
        "failed": len(jobs),
        "retryable": len(jobs) - manual,
        "manual": manual,
        "retried_today": retried_today,
        "by_code": suggestions,
    }
