"""检索和切片预览使用同一个发布版本谓词。"""
from sqlalchemy import and_, or_

from app.db.models import Chunk, Document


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
