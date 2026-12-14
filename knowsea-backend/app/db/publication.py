"""检索和切片预览使用同一个发布版本谓词。"""
import hashlib

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.db.models import Chunk, ConnectorSource, Document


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


def check_connector_target(db: Session, doc: Document) -> None:
    """手工重试和最终发布均核对来源，旧任务不能使已被替换的版本重新上线。"""
    if doc.source_type != "connector" or not doc.origin_uri:
        return
    key = connector_source_id(doc.kb_id, doc.origin_uri)
    target = db.scalar(select(ConnectorSource.target_id).where(ConnectorSource.id == key).with_for_update())
    # 升级前的待执行任务尚无来源记录。历史停用版只有经新一次同步明确选中才能恢复。
    if (target and target != doc.id) or (not target and doc.status == "inactive"):
        raise ConflictError("该文件已切换版本，请在连接器重新同步", code="CONNECTOR_VERSION_REPLACED")


def retire_connector_versions(db: Session, doc: Document) -> None:
    """与新版本发布使用同一事务；保留旧文档及其原件，供历史引用和回退。"""
    if doc.source_type != "connector" or not doc.origin_uri:
        return
    check_connector_target(db, doc)
    db.execute(update(Document).where(
        Document.kb_id == doc.kb_id, Document.source_type == "connector",
        Document.origin_uri == doc.origin_uri, Document.id != doc.id, Document.status == "ready",
    ).values(status="inactive"))
