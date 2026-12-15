"""只管理部署集合及系统登记的影子集合，不暴露同一 Milvus 上的其他租户。"""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import permission
from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.db.base import get_db
from app.db.models import IndexRun
from app.integrations.vectorstores import get_vector_store
from app.services import profiles, vector_admin
from app.services.access import event

router = APIRouter(prefix='/vectors', tags=['vectors'])


class Rebuild(BaseModel):
    profile: str | None = Field(None, min_length=1, max_length=64)
    retry_of: str | None = Field(None, min_length=1, max_length=64)


def _out(run):
    return dict(id=run.id, profile=run.profile, collection=run.collection, status=run.status, total=run.total,
                written=run.written, message=run.message, created_at=run.created_at, updated_at=run.updated_at)


@router.get('/runs')
def runs(db: Session = Depends(get_db), scope=Depends(permission('vectors'))):
    vector_admin.expire(db)
    db.commit()
    return [_out(r) for r in db.scalars(select(IndexRun).order_by(IndexRun.created_at.desc()).limit(50))]


@router.post('/rebuild', status_code=202)
def rebuild(body: Rebuild, db: Session = Depends(get_db), scope=Depends(permission('vectors'))):
    run, revision = vector_admin.register(db, scope, body.profile, body.retry_of)
    result = _out(run)
    db.expunge(run)
    vector_admin.launch(sessionmaker(db.get_bind(), expire_on_commit=False, autoflush=False), run, revision)
    return result


@router.get('')
def inventory(db: Session = Depends(get_db), scope=Depends(permission('vectors'))):
    profile = profiles.active(db)
    result = dict(backend=settings.vector_store, model=profile.name, profile=profile.id, dimension=profile.dimension,
                  active=profile.collection, connected=None, collections=[], hybrid=settings.milvus_hybrid)
    if settings.vector_store != 'milvus':
        return result
    known = dict(db.execute(select(IndexRun.collection, IndexRun.status)).all())
    db.commit()
    try:
        client = get_vector_store(profile)._connect(timeout=5)
        existing = set(client.list_collections(timeout=5))
    except Exception:
        return {**result, 'connected': False}
    result['connected'] = True
    for name in sorted(existing & (set(known) | {profile.collection, settings.milvus_collection}),
                       key=lambda n: (n != profile.collection, n)):
        try:
            info = vector_admin.describe(client, name)
        except Exception:
            info = dict(name=name, state='Unknown', count=None, dimension=None, indexes=[])
        result['collections'].append(dict(**info, building=known.get(name) == 'running'))
    return result


@router.post('/collections/{name}/{action}')
def manage(name: str, action: Literal['load', 'release'], db: Session = Depends(get_db),
           scope=Depends(permission('vectors'))):
    if settings.vector_store != 'milvus':
        raise ConflictError('当前未启用 Milvus')
    binding = profiles.lock_binding(db)
    run = db.scalar(select(IndexRun).filter_by(collection=name).with_for_update())
    if name != settings.milvus_collection and (not run or run.collection != name):
        raise NotFoundError('collection', name)
    if run and run.status == 'running':
        raise ConflictError('不能操作正在构建的集合')
    if action == 'release' and name == (binding.collection or settings.milvus_collection):
        raise ConflictError('不能释放当前集合')
    # 已完成的旧集合不会被重建任务复用，不需要在外部请求期间持锁。
    db.commit()
    try:
        client = get_vector_store()._connect(timeout=5)
        method = client.load_collection if action == 'load' else client.release_collection
        method(collection_name=name, timeout=settings.milvus_timeout)
    except Exception as exc:
        raise ConflictError('集合操作失败，请检查 Milvus 连接和集合状态') from exc
    event(db, scope.user_id, 'collection.' + action, name[:160])
    db.commit()
    return {'collection': name}
