"""只向本次运行独占的新集合写入；旧集合永不自动删除。"""
import logging
import math
import threading
import time
from dataclasses import replace
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, update

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import APIError, ConflictError
from app.core.utils import new_id
from app.db import leases
from app.db.models import Chunk, Document, IndexRun, User, ModelChangeLog
from app.integrations.vectorstores import get_vector_store
from app.integrations.vectorstores.milvus import DENSE_FIELD, SPARSE_FIELD, _metric
from app.lm import embedding
from app.services import access, profiles
from app.services.model_tuning import embedding_batch

logger = logging.getLogger(__name__)


def describe(client, name):
    opts = dict(collection_name=name, timeout=min(settings.milvus_timeout, 5))
    fields = {f['name']: f for f in client.describe_collection(**opts)['fields']}
    dim = fields.get(DENSE_FIELD, {}).get('params', {}).get('dim')
    state = client.get_load_state(**opts)['state']
    indexes = []
    for key in client.list_indexes(**opts):
        info = client.describe_index(index_name=key, **opts) or {}
        indexes.append(dict(name=key, field=info.get('field_name'), type=info.get('index_type'),
                            metric=info.get('metric_type'), state=info.get('state'),
                            indexed=info.get('indexed_rows'), pending=info.get('pending_index_rows')))
    return dict(name=name, dimension=int(dim) if dim else None, sparse=SPARSE_FIELD in fields,
                count=int(client.get_collection_stats(**opts)['row_count']), indexes=indexes,
                state=getattr(state, 'name', str(state)))


def expire(db):
    db.execute(update(IndexRun).where(IndexRun.status == 'running', IndexRun.lease_expires_at <= leases.now())
               .values(status='failed', message='任务租约已过期，未切换集合', lease_expires_at=None))


def register(db, scope, ident=None, retry_of=None):
    if settings.vector_store != 'milvus':
        raise ConflictError('当前未启用 Milvus')
    access.require(scope, 'vectors')
    binding = profiles.lock_binding(db)
    expire(db)
    if db.scalar(select(IndexRun.id).filter_by(status='running').limit(1).with_for_update()):
        raise ConflictError('已有索引重建任务在运行')
    if retry_of:
        original = db.get(IndexRun, retry_of, with_for_update=True)
        if not original or original.status != 'failed' or ident:
            raise ConflictError('只能按原模型重试失败的重建任务')
        ident = original.profile
    if ident and ident != binding.profile:
        access.require(scope, 'models')
    profile = profiles.active(db, ident=ident or binding.profile, locked=binding)
    run = IndexRun(id=new_id('idx', 16), collection='ks_' + uuid4().hex, profile=profile.id,
                   requested_by=scope.user_id, execution_id=uuid4().hex, status='running',
                   lease_expires_at=leases.deadline(), message='等待模型和索引校验')
    db.add(run)
    access.event(db, scope.user_id, 'index.rebuild', run.id, profile=run.profile, retry_of=retry_of)
    revision = binding.revision
    db.commit()
    return run, revision


def _authorize(db, run, binding):
    if run.requested_by == 'dev' and not settings.auth_enabled:
        scope = AccessScope(user_id='dev', is_admin=True)
    else:
        scope = access.resolve(db, db.get(User, run.requested_by))
    access.require(scope, 'vectors')
    if run.profile != binding.profile:
        access.require(scope, 'models')
    return scope


def _check(dense, sparse, dimension):
    if (len(dense) != dimension or not any(dense) or not all(map(math.isfinite, dense))
            or (settings.milvus_hybrid and (not sparse or not all(map(math.isfinite, sparse.values()))))):
        raise ConflictError('向量维度、数值或混合检索所需稀疏向量无效')


def _verify(client, name, dimension, total, probe):
    opts = dict(collection_name=name, timeout=settings.milvus_timeout)
    client.flush(**opts)
    client.load_collection(**opts)
    until = time.monotonic() + settings.milvus_timeout
    required = {DENSE_FIELD: _metric()}
    if settings.milvus_hybrid:
        required[SPARSE_FIELD] = 'IP'
    while True:
        info = describe(client, name)
        if info['dimension'] != dimension or (settings.milvus_hybrid and not info['sparse']):
            raise ConflictError('集合结构与模型不兼容')
        ready = {i['field']: i['metric'] for i in info['indexes'] if i['state'] == 'Finished' and not i['pending']}
        if info['state'] == 'Loaded' and required.items() <= ready.items():
            break
        if any(i['state'] == 'Failed' for i in info['indexes']) or time.monotonic() >= until:
            raise ConflictError('索引构建失败或未在限时内就绪')
        time.sleep(1)
    count = client.query(output_fields=['count(*)'], consistency_level='Strong', **opts)[0]['count(*)']
    if count != total:
        raise ConflictError('集合可见行数与源数据不符')
    if total:
        for field, metric in required.items():
            hits = client.search(data=[probe['dense' if field == DENSE_FIELD else 'sparse']], anns_field=field,
                                 search_params={'metric_type': metric}, limit=1, consistency_level='Strong', **opts)
            if field == DENSE_FIELD and (not hits or not hits[0]):
                raise ConflictError('新集合未通过试检索')


def _build(sessions, run, revision):
    # 待审版本也可能在切换后发布，必须进入影子集合；SQL 发布谓词仍禁止提前召回。
    from app.db.platform import Revision
    from app.db.platform_schema import platform_enabled
    included = and_(Document.status.in_(['ready', 'inactive']),
                    Chunk.ingest_revision.is_not_distinct_from(Document.active_revision))
    if platform_enabled():
        included = or_(included, Chunk.ingest_revision.in_(select(Revision.id).filter_by(status='pending')))
    source = select(Chunk.id, Chunk.kb_id, Chunk.search_text, Chunk.content).join(Document).where(
        Chunk.kb_id == Document.kb_id, included)
    with sessions.begin() as db:
        binding = profiles.lock_binding(db)
        _authorize(db, run, binding)
        if binding.revision != revision:
            raise ConflictError('语料已变化，请重新发起重建')
        profile = replace(profiles.active(db, ident=run.profile, locked=binding), collection=run.collection)
        if db.execute(source.where(Chunk.vector_status == 'pending').limit(1)).first():
            raise ConflictError('存在正在修改的切片，请稍后重试')
        source = source.where(Chunk.vector_status == 'ready')
        total = db.scalar(select(func.count()).select_from(source.subquery()))
        size = embedding_batch(db)
        leases.renew(db, IndexRun, run.id, run.execution_id)
        db.execute(update(IndexRun).where(IndexRun.id == run.id).values(total=total, message='校验模型并构建影子集合'))
    probe = profiles.query(profile, '知识库检索校验', embedding.generate_query_embedding) or {}
    _check(probe.get('dense', []), probe.get('sparse'), profile.dimension)
    if not total:
        sample = profiles.docs(profile, ['空库文档编码校验'], embedding.generate_embeddings) or {}
        _check((sample.get('dense') or [[]])[0], (sample.get('sparse') or [{}])[0], profile.dimension)
    store = get_vector_store(profile)
    client = store._connect()
    if client.has_collection(collection_name=run.collection, timeout=settings.milvus_timeout):
        raise ConflictError('目标集合已存在，禁止覆盖')
    store._ensure_collection(profile.dimension, settings.milvus_hybrid)
    written, last = 0, None
    while written < total:
        with sessions() as db:
            stmt = source if last is None else source.where(Chunk.id > last)
            batch = db.execute(stmt.order_by(Chunk.id).limit(size)).all()
        if not batch:
            raise ConflictError('源数据在构建期间发生变化')
        vectors = profiles.docs(profile, [r.search_text or r.content for r in batch], embedding.generate_embeddings) or {}
        dense, sparse = vectors.get('dense', []), vectors.get('sparse') or [{} for _ in batch]
        if len(dense) != len(batch) or len(sparse) != len(batch):
            raise ConflictError('文档向量返回数量不符')
        items = []
        for row, d, s in zip(batch, dense, sparse):
            _check(d, s, profile.dimension)
            items.append(dict(chunk_id=row.id, kb_id=row.kb_id, dense_vector=d, sparse_vector=s))
        if store.upsert(items) != len(items):
            raise ConflictError('Milvus 确认的写入数量不符')
        last, written = batch[-1].id, written + len(items)
        with sessions.begin() as db:
            leases.renew(db, IndexRun, run.id, run.execution_id)
            db.execute(update(IndexRun).where(IndexRun.id == run.id).values(written=written))
    _verify(client, run.collection, profile.dimension, total, probe)
    with sessions.begin() as db:
        binding = profiles.lock_binding(db)
        leases.renew(db, IndexRun, run.id, run.execution_id)
        scope = _authorize(db, run, binding)
        if binding.revision != revision or written != total:
            raise ConflictError('重建期间语料或绑定发生变化，未切换，请重试')
        if run.profile != binding.profile:
            db.add(ModelChangeLog(id=new_id('mlog'), action='activate', target='runtime:embedding',
                                  operator=scope.username, detail=dict(before=binding.profile, after=run.profile, run=run.id)))
        access.event(db, run.requested_by, 'index.activate', run.id, previous=binding.collection or settings.milvus_collection)
        binding.collection, binding.profile = run.collection, run.profile
        binding.revision += 1
        db.execute(update(IndexRun).where(IndexRun.id == run.id).values(
            status='success', lease_expires_at=None, message='校验通过，已切换集合'))


def execute(sessions, run, revision):
    try:
        with leases.heartbeat(sessions, IndexRun, run.id, run.execution_id):
            _build(sessions, run, revision)
    except Exception as exc:
        logger.warning('索引重建失败 %s: %s', run.id, type(exc).__name__)
        message = exc.message if isinstance(exc, APIError) else '重建失败，请检查模型、Milvus 和服务状态'
        with sessions.begin() as db:
            db.execute(update(IndexRun).filter_by(id=run.id, execution_id=run.execution_id, status='running')
                       .values(status='failed', lease_expires_at=None, message=message[:200]))


def launch(sessions, run, revision):
    threading.Thread(target=execute, args=(sessions, run, revision), name=run.id, daemon=True).start()
