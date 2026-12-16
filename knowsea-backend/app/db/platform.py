"""知识平台增量表，不修改既有文档/切片或会话的列。"""
from datetime import datetime

from sqlalchemy import JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy import DateTime

from app.db.base import Base
from app.db.leases import now
from app.db.models import TABLE_OPTIONS

PRECISE_TIME = DateTime().with_variant(DATETIME(fsp=6), "mysql")


class Domain(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'knowledge_domains'
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(64), unique=True)
    answer_mode: Mapped[str] = mapped_column(String(16), default='rag')
    active: Mapped[bool] = mapped_column(default=True)
    epoch: Mapped[int] = mapped_column(default=1)


class Application(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'applications'
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    active: Mapped[bool] = mapped_column(default=True)
    quota: Mapped[int]
    members: Mapped[list] = mapped_column(JSON)
    epoch: Mapped[int] = mapped_column(default=1)


class Grant(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'app_grants'
    app: Mapped[str] = mapped_column(String(32), primary_key=True)
    domain: Mapped[str] = mapped_column(String(32), primary_key=True)
    operation: Mapped[str] = mapped_column(String(16), primary_key=True)
    valid_to: Mapped[str] = mapped_column(String(10))


class Delegation(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'platform_delegations'
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    app: Mapped[str] = mapped_column(String(32))
    employee: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int]
    epoch: Mapped[int]
    expires: Mapped[datetime]


class Revision(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'content_revisions'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), index=True)
    series: Mapped[str] = mapped_column(String(64), index=True)
    parent: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(32))
    valid_to: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    author: Mapped[str] = mapped_column(String(128))
    created: Mapped[datetime] = mapped_column(PRECISE_TIME, default=now)
    snapshot: Mapped[list] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default='pending')


class PublicationEvent(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'publication_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(255))
    created: Mapped[datetime] = mapped_column(PRECISE_TIME, default=now)


class Call(Base):
    __tablename__ = 'service_calls'
    __table_args__ = (UniqueConstraint('app', 'employee', 'dedup'), TABLE_OPTIONS)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    app: Mapped[str] = mapped_column(String(32), index=True)
    employee: Mapped[str] = mapped_column(String(64))
    domain: Mapped[str] = mapped_column(String(32))
    operation: Mapped[str] = mapped_column(String(16))
    policy: Mapped[str] = mapped_column(String(64))
    dedup: Mapped[str | None] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    created: Mapped[datetime] = mapped_column(PRECISE_TIME, default=now, index=True)
    status: Mapped[int] = mapped_column(default=0)
    outcome: Mapped[str] = mapped_column(String(40), default='running')
    elapsed_ms: Mapped[int | None]
    channels: Mapped[list] = mapped_column(JSON, default=list)
    cost: Mapped[float | None]
    degraded: Mapped[bool | None]


class Evidence(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'call_evidence'
    ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    call_id: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[str] = mapped_column(String(64))
    chunk_id: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))  # candidate / used / cited / returned


class FeedbackEvent(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'platform_feedback_events'
    call_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    feedback_id: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))


class MessageRevision(Base):
    __table_args__ = TABLE_OPTIONS
    __tablename__ = 'platform_message_revisions'
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[str] = mapped_column(String(64))


TABLES = [m.__table__ for m in (MessageRevision, Domain, Application, Grant, Delegation, Revision,
                                PublicationEvent, Call, Evidence, FeedbackEvent)]
