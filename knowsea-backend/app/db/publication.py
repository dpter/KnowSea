"""检索和切片预览使用同一个发布版本谓词。"""
import hashlib

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.db.models import Chunk, ConnectorSource, Document, UploadHead, UploadVersion


def published_chunk():
    return and_(
        Chunk.vector_status == "ready",
        or_(
            and_(Document.active_revision.is_(None), Chunk.ingest_revision.is_(None),
                 Document.status == "ready"),
            and_(Document.active_revision.is_not(None),
                 Chunk.ingest_revision == Document.active_revision,
                 Document.status == "ready"),
        ),
    )


def connector_source_id(kb_id: str, origin: str) -> str:
    return hashlib.sha256(f"{kb_id}\0{origin}".encode()).hexdigest()


def upload_head(db, doc):
    version = db.get(UploadVersion, doc.id)
    if version is None:
        return None
    return db.get(UploadHead, version.series_id, with_for_update=True, populate_existing=True)


def version_ids(series_id):
    return select(UploadVersion.document_id).where(UploadVersion.series_id == series_id)


def check_connector_target(db: Session, doc: Document) -> None:
    """手工重试和最终发布均核对来源，旧任务不能使已被替换的版本重新上线。"""
    if doc.status == "deleted":
        raise ConflictError("已删除的文档不能重新发布")
    if doc.source_type == "upload":
        head = upload_head(db, doc)
        if doc.status == "inactive" or (head and head.target_id != doc.id):
            raise ConflictError("请在版本管理中启用该版本")
        return
    if doc.source_type != "connector" or not doc.origin_uri:
        return
    key = connector_source_id(doc.kb_id, doc.origin_uri)
    target = db.scalar(select(ConnectorSource.target_id).where(ConnectorSource.id == key).with_for_update())
    # 升级前的待执行任务尚无来源记录。历史停用版只有经新一次同步明确选中才能恢复。
    if (target and target != doc.id) or (not target and doc.status == "inactive"):
        raise ConflictError("该文件已切换版本，请在连接器重新同步", code="CONNECTOR_VERSION_REPLACED")


def retire_connector_versions(db: Session, doc: Document) -> None:
    """与新版本发布使用同一事务；保留旧文档及其原件，供历史引用和回退。"""
    check_connector_target(db, doc)
    if doc.source_type == "upload":
        head = upload_head(db, doc)
        if head:
            db.execute(update(Document).where(
                Document.id.in_(version_ids(head.series_id)), Document.id != doc.id,
                Document.status == "ready").values(status="inactive"))
        return
    if doc.source_type != "connector" or not doc.origin_uri:
        return
    db.execute(update(Document).where(
        Document.kb_id == doc.kb_id, Document.source_type == "connector",
        Document.origin_uri == doc.origin_uri, Document.id != doc.id, Document.status == "ready",
    ).values(status="inactive"))
