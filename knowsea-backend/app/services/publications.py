"""仅接管显式绑定的知识域。暂存索引与生效指针分离，切换由人工审核触发。"""
import hashlib
import json
import logging

from datetime import date

from sqlalchemy import select, update

from app.core.config import settings
from app.core.errors import APIError, ConflictError, ForbiddenError
from app.core.utils import new_id
from app.db.models import Chunk, Document, DocumentPolicy, IngestJob, UploadVersion, KnowledgeBase, User
from app.db.platform import Domain, PublicationEvent, Revision
from app.db.platform_schema import begin_write, lock_domain, platform_enabled
from app.db.publication import check_connector_target
from app.services import access
from app.services.chunk_quality import build_search_text, score_chunk


def managed(db, kb, *, lock=False):
    if not platform_enabled():
        return False
    if lock:
        return lock_domain(db, kb) is not None
    return db.scalar(select(Domain.code).filter_by(kb_id=kb)) is not None


def live(db, series):
    return db.scalar(select(Revision).filter_by(series=series, status='live'))


def rows(db, doc, revision):
    return list(db.scalars(select(Chunk).filter_by(document_id=doc.id, kb_id=doc.kb_id,
        ingest_revision=revision).order_by(Chunk.block_order, Chunk.id)))


def capture(parts):
    return [dict(id=c.id, text=c.content, page=c.page_no, section=c.section_path) for c in parts]


def digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def record(db, rev, action, actor, reason):
    db.add(PublicationEvent(revision=rev.id, actor=actor, action=action, reason=reason))


def stage(db, doc, revision, actor, source, count):
    check_connector_target(db, doc)
    link = db.get(UploadVersion, doc.id)
    series = link.series_id if link else doc.id
    previous = live(db, series)
    if link and not previous and db.scalar(select(Revision.id).filter_by(series=series, status='withdrawn')):
        raise ConflictError('来源已撤回，不能继续发布旧候选')
    parts = rows(db, doc, revision)
    if not doc.title.strip() or not doc.version.strip():
        raise ConflictError('标题、版本不能为空')
    if not parts or len(parts) != count or any(c.vector_status != 'ready' for c in parts):
        raise ConflictError('待审核索引不完整')
    for old in db.scalars(select(Revision).filter_by(series=series, status='pending')):
        old.status = 'superseded'
        obsolete = db.get(Document, old.document_id)
        if obsolete.id != doc.id and obsolete.status == 'review':
            obsolete.status = 'superseded'
        record(db, old, 'superseded', actor, '更新的候选已完成索引')
    snapshot = capture(parts)
    candidate = Revision(id=revision, document_id=doc.id, series=series, parent=previous.id if previous else None,
        title=doc.title, version=doc.version, valid_to=doc.valid_to, source=source, author=actor or 'system',
        snapshot=snapshot, fingerprint=digest(snapshot))
    db.add(candidate)
    record(db, candidate, 'submitted', actor or 'system', '索引已核验，等待人工审核')
    if doc.status != 'ready':
        doc.status = 'review'
    db.flush()


def stage_edit(db, chunk, doc, body, scope):
    """为候选创建独立 ID。耗时的编码与外部写入不占用发布锁。"""
    from app.integrations.vectorstores import get_vector_store
    from app.services import profiles
    from app.services.chunk_edit import _embed

    if doc.status != 'ready' or not body or not doc.active_revision:
        raise ConflictError('只能编辑当前生效的非空正文')
    actor, chunk_id = scope.username or scope.user_id, chunk.id
    revision, previous, doc_id, kb_id = new_id('rev', 32), doc.active_revision, doc.id, doc.kb_id
    parts = rows(db, doc, previous)
    if len(parts) != doc.chunk_count or not any(part.id == chunk.id for part in parts):
        raise ConflictError('当前版本已经变化')
    candidates = []
    for part in parts:
        text = body if part.id == chunk.id else part.content
        note = None if part.id == chunk.id else part.retrieval_note
        candidates.append(Chunk(id=new_id('chunk', 32), kb_id=kb_id, document_id=doc_id,
            ingest_revision=revision, content=text, block_order=part.block_order, block_type=part.block_type,
            page_no=part.page_no, section_path=part.section_path, vector_status='ready', retrieval_note=note,
            search_text=build_search_text(doc.title, part.section_path, note, text),
            quality_score=score_chunk(text, part.section_path, note), edited_by=actor,
            image_refs=part.image_refs, tags=part.tags))
    profile = profiles.active(db) if settings.vector_store == 'milvus' else None
    db.rollback()  # 候选是独立对象，释放认证及当前版本的只读快照
    store = get_vector_store(profile) if profile else None
    attempted = []
    try:
        if store:
            for start in range(0, len(candidates), 32):
                batch = candidates[start:start + 32]
                items = [_embed(c, profile) for c in batch]
                attempted.extend(c.id for c in batch)
                if store.upsert(items) != len(items):
                    raise ConflictError('候选索引写入不完整，原版本保持生效')
                for c in batch:
                    c.embedding_model, c.vector_id = profile.name[:64], c.id
        begin_write(db)
        if not lock_domain(db, kb_id):
            raise ConflictError('知识域已变化')
        doc = db.get(Document, doc_id, populate_existing=True, with_for_update=True)
        if (not doc or doc.status != 'ready' or doc.active_revision != previous
                or doc.active_job_id or doc.kb_id != kb_id or len(candidates) != doc.chunk_count):
            raise ConflictError('当前版本已经变化')
        latest = access.resolve(db, db.get(User, scope.user_id, populate_existing=True))
        if (latest.extra.get('revision') != scope.extra.get('revision')
                or not access.can(latest, 'chunk', kb_id)
                or not db.scalar(select(Document.id).where(Document.id == doc_id, *access.conditions(latest)))):
            raise ForbiddenError('当前编辑权限已变化')
        access.event(db, scope.user_id, 'chunk.update', chunk_id)
        profiles.note_write(db, profile)
        db.add_all(candidates)
        db.flush()
        stage(db, doc, revision, actor, 'edit', doc.chunk_count)
    except Exception as exc:
        db.rollback()
        if attempted:
            try:
                store.delete_chunks(attempted)
            except Exception:
                logging.getLogger(__name__).warning('候选向量清理失败，未发布 ID 不参与召回')
        if isinstance(exc, APIError):
            raise
        raise ConflictError('候选切片写入失败，原版本保持生效') from exc
    db.commit()
    return chunk


def decide(db, scope, ident, action, reason):
    # 同域发布、撤回和额度校验共用域锁，锁后重新读取候选与权限。
    begin_write(db)
    kb_id = db.scalar(select(Document.kb_id).join(Revision, Revision.document_id == Document.id)
                      .where(Revision.id == ident))
    if not kb_id or not lock_domain(db, kb_id):
        raise ConflictError('修订不存在或知识域已变化')
    expected = 'live' if action == 'withdraw' else 'pending'
    changed = db.execute(update(Revision).where(Revision.id == ident, Revision.status == expected)
                         .values(status=expected))
    if changed.rowcount != 1:
        raise ConflictError('修订状态已改变，请刷新')
    db.expire_all()
    latest = access.resolve(db, db.get(User, scope.user_id))
    if latest.extra.get('revision') != scope.extra.get('revision'):
        raise ForbiddenError()
    scope = latest
    rev = db.get(Revision, ident, populate_existing=True)
    doc = db.get(Document, rev.document_id, populate_existing=True, with_for_update=True)
    if not doc or not managed(db, doc.kb_id) or not access.can(scope, 'manage', doc.kb_id):
        raise ForbiddenError()
    if not db.scalar(select(Document.id).where(Document.id == doc.id, *access.conditions(scope))):
        raise ForbiddenError()
    if action == 'withdraw':
        if doc.active_revision != ident or doc.status != 'ready':
            raise ConflictError('不是生效版本')
        rev.status, doc.status = 'withdrawn', 'inactive'
        for pending in db.scalars(select(Revision).filter_by(parent=ident, status='pending')):
            pending.status = 'superseded'
            obsolete = db.get(Document, pending.document_id)
            if obsolete.status == 'review':
                obsolete.status = 'superseded'
            record(db, pending, 'superseded', scope.user_id, '原版本已撤回')
    elif action == 'reject':
        rev.status = 'rejected'
        if doc.status == 'review':
            doc.status = 'rejected'
        if rev.parent:
            from app.db.publication import upload_head
            head = upload_head(db, doc)
            if head and head.target_id == doc.id:
                head.target_id = db.get(Revision, rev.parent).document_id
    else:
        check_connector_target(db, doc)
        previous = live(db, rev.series)
        if (previous.id if previous else None) != rev.parent or doc.active_job_id or doc.status not in ('ready', 'review'):
            raise ConflictError('前置版本已变化或任务进行中')
        if doc.valid_to:
            try:
                valid = date.fromisoformat(doc.valid_to).isoformat() >= access.today()
            except ValueError:
                valid = False
            if not valid:
                raise ConflictError('文档已过期或有效期无效')
        if db.get(KnowledgeBase, doc.kb_id).status != 'active':
            raise ConflictError('知识库未启用')
        from app.services import profiles
        profiles.note_write(db)
        parts = rows(db, doc, ident)
        if (not parts or any(c.vector_status != 'ready' for c in parts) or digest(capture(parts)) != rev.fingerprint
                or (doc.title, doc.version, doc.valid_to) != (rev.title, rev.version, rev.valid_to)):
            raise ConflictError('候选内容或索引发生变化')
        if previous:
            old = db.get(Document, previous.document_id)
            if old.active_revision != previous.id or old.status != 'ready' or old.active_job_id:
                raise ConflictError('现行来源已变化')
            if not db.scalar(select(Document.id).where(Document.id == old.id, *access.conditions(scope, 'manage'),
                    *access.conditions(scope))):
                raise ForbiddenError()
            if old.id != doc.id:
                old_rule, new_rule = db.get(DocumentPolicy, old.id), db.get(DocumentPolicy, doc.id)
                if ((old_rule.principals if old_rule else None) != (new_rule.principals if new_rule else None)
                        or (old.security_level, old.department) != (doc.security_level, doc.department)):
                    raise ConflictError('候选与现行资料的可见范围不一致，请先复核权限')
            previous.status = 'replaced'
            record(db, previous, 'replaced', scope.user_id, reason)
            if old.id != doc.id:
                old.status = 'inactive'
        rev.status = 'live'
        doc.active_revision, doc.status, doc.chunk_count = ident, 'ready', len(parts)
    if action in ('approve', 'reject'):
        db.execute(update(IngestJob).where(IngestJob.document_id == doc.id, IngestJob.execution_id == ident)
                   .values(stage='ready' if action == 'approve' else 'rejected', updated_at=IngestJob.updated_at))
    record(db, rev, action, scope.user_id, reason)
    db.execute(update(Domain).where(Domain.kb_id == doc.kb_id).values(epoch=Domain.epoch + 1))
    db.commit()
    return {'revision': ident, 'status': rev.status}
