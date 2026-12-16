"""知识平台管理。只接管显式绑定的空库，不批量开放旧资料。"""
import hashlib
import math
import secrets
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_scope
from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, ForbiddenError
from app.db.base import get_db
from app.db.leases import now
from app.db.models import Connector, Document, IngestJob, KnowledgeBase, User
from app.db.platform import Application, Call, Delegation, Domain, Grant, PublicationEvent, Revision
from app.db.platform_schema import begin_write, platform_enabled
from app.services import access, publications

router = APIRouter(prefix='/platform', tags=['platform'])
Code = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,31}$')]
Operation = Literal['search', 'answers', 'feedback', 'evidence']
DB = Annotated[Session, Depends(get_db)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Binding(Input):
    code: Code
    kb_id: str = Field(min_length=1, max_length=64)
    answer_mode: Literal['rag', 'clauses'] | None = None
    active: bool = True


class Client(Input):
    code: Code
    name: str = Field(min_length=1, max_length=80)
    members: list[str] = Field(max_length=500)
    quota: int = Field(ge=1, le=1000000)
    active: bool = True


class Permissions(Input):
    app: Code
    domain: Code
    operations: set[Operation]
    valid_to: date


class Decision(Input):
    action: Literal['approve', 'reject', 'withdraw']
    reason: str = Field(min_length=1, max_length=255)


def require_platform(scope=Depends(current_scope)):
    if not platform_enabled() or 'revision' not in scope.extra:
        raise ForbiddenError('平台管理未启用或账号未初始化')
    return scope


def admin(scope=Depends(require_platform)):
    if not (scope.is_admin or 'super' in scope.extra['roles']):
        raise ForbiddenError()
    return scope


def save(db, scope, action, target, **details):
    access.event(db, scope.user_id, 'platform.' + action, target, **details)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError('编码、绑定或授权重复，请刷新') from exc
    return {'saved': True}


@router.get('/status')
def platform_status(db: DB, scope=Depends(admin)):
    # 不返回连接地址、账号、文件路径或密钥。配置状态不是后端服务可用性探测。
    return dict(database=db.get_bind().dialect.name, vector_store=settings.vector_store,
        open=settings.platform_open, answers=settings.platform_open and settings.platform_answers,
        quality_demo=settings.platform_quality_demo and settings.platform_open,
        domains=sum(access.can(scope, 'manage', kb) for kb in db.scalars(select(Domain.kb_id))),
        applications=db.scalar(select(func.count()).select_from(Application).where(Application.active)),
        pending=db.scalar(select(func.count(Revision.id)).join(Document, Document.id == Revision.document_id)
            .where(Revision.status == 'pending', *access.conditions(scope, 'manage'), *access.conditions(scope))),
        calls=db.scalar(select(func.count(Call.id)).where(Call.created >= now() - timedelta(hours=24))))


@router.get('/domains')
def domains(db: DB, scope=Depends(admin)):
    return [dict(code=d.code, kb_id=d.kb_id, active=d.active, name=k.name, answer_mode=d.answer_mode)
            for d, k in db.execute(select(Domain, KnowledgeBase).join(KnowledgeBase, Domain.kb_id == KnowledgeBase.id))
            if access.can(scope, 'manage', d.kb_id)]


@router.get('/catalog')
def catalog(db: DB, scope=Depends(admin)):
    visible = domains(db, scope)
    return dict(domains=visible, applications=[Client.model_validate(a, from_attributes=True)
        for a in db.scalars(select(Application))], grants=list(db.scalars(
            select(Grant).where(Grant.domain.in_([d['code'] for d in visible])))),
        users=[dict(id=u.id, name=u.display_name or u.username) for u in db.scalars(select(User).filter_by(is_active=True))],
        open=settings.platform_open, answers=settings.platform_open and settings.platform_answers)


def start_admin_write(db, scope):
    begin_write(db)
    latest = access.resolve(db, db.get(User, scope.user_id, populate_existing=True))
    if latest.extra.get('revision') != scope.extra.get('revision'):
        raise ForbiddenError('权限已变更，请重新登录')
    return admin(require_platform(latest))


@router.put('/domains')
def bind(body: Binding, db: DB, scope=Depends(admin)):
    scope = start_admin_write(db, scope)
    access.require(scope, 'manage', body.kb_id)
    kb = db.get(KnowledgeBase, body.kb_id, with_for_update=True)
    domain = db.get(Domain, body.code, with_for_update=True)
    if domain:
        if body.answer_mode and body.answer_mode != domain.answer_mode:
            raise ConflictError('已绑定的知识域不能切换问答模式')
        if domain.kb_id != body.kb_id:
            raise ConflictError('已绑定的域不能转移')
        db.execute(update(Domain).where(Domain.code == body.code).values(active=body.active, epoch=Domain.epoch + 1))
    else:
        if not kb or kb.status != 'active' or db.scalar(select(Document.id).filter_by(kb_id=body.kb_id)):
            raise ConflictError('请选择启用的空库，历史资料不得直接发布')
        if db.scalar(select(Connector.id).filter_by(kb_id=body.kb_id)):
            raise ConflictError('请选用未配置连接器的空库')
        db.add(Domain(**body.model_dump(exclude_none=True)))
    return save(db, scope, 'domain', body.code, active=body.active, kb=body.kb_id,
                answer_mode=domain.answer_mode if domain else body.answer_mode or 'rag')


@router.put('/applications')
def application(body: Client, db: DB, scope=Depends(admin)):
    scope = start_admin_write(db, scope)
    if len(body.members) != db.scalar(select(func.count(User.id)).where(User.id.in_(body.members), User.is_active)):
        raise BadRequestError('成员重复、停用或不存在')
    if db.get(Application, body.code):
        db.execute(update(Application).where(Application.code == body.code).values(
            **body.model_dump(exclude={'code'}), epoch=Application.epoch + 1))
    else:
        db.add(Application(**body.model_dump()))
    return save(db, scope, 'application', body.code, active=body.active, quota=body.quota, members=body.members)


@router.put('/grants')
def authorize(body: Permissions, db: DB, scope=Depends(admin)):
    scope = start_admin_write(db, scope)
    domain = db.get(Domain, body.domain)
    if not domain or not db.get(Application, body.app, with_for_update=True):
        raise BadRequestError('应用或域不存在')
    access.require(scope, 'manage', domain.kb_id)
    if domain.answer_mode == 'rag' and 'answers' in body.operations:
        raise BadRequestError('对外问答仅支持条款核验域，通用域请使用检索或工作台问答')
    db.execute(delete(Grant).filter_by(app=body.app, domain=body.domain))
    db.add_all(Grant(app=body.app, domain=body.domain, operation=op, valid_to=body.valid_to.isoformat())
               for op in body.operations)
    db.execute(update(Application).where(Application.code == body.app).values(epoch=Application.epoch + 1))
    return save(db, scope, 'grant', body.app, **body.model_dump(mode='json'))


@router.post('/delegations/{code}')
def delegate(code: Code, db: DB, response: Response, scope=Depends(require_platform)):
    client = db.get(Application, code)
    if not settings.platform_open or not client or not client.active or scope.user_id not in client.members:
        raise ForbiddenError()
    token = secrets.token_urlsafe(32)
    db.execute(delete(Delegation).where(Delegation.expires <= now()))
    db.add(Delegation(digest=hashlib.sha256(token.encode()).hexdigest(), app=code, employee=scope.user_id,
        revision=scope.extra['revision'], epoch=client.epoch, expires=now() + timedelta(minutes=10)))
    save(db, scope, 'delegate', code)
    response.headers['Cache-Control'] = 'no-store'
    return {'token': token, 'expires_in': 600}


@router.get('/revisions')
def reviews(db: DB, scope=Depends(require_platform)):
    stmt = select(Revision, Document, Domain).join(Document, Document.id == Revision.document_id).join(
        Domain, Domain.kb_id == Document.kb_id).where(*access.conditions(scope, 'manage'),
        *access.conditions(scope, 'read')).order_by(Revision.created.desc(), Revision.id.desc())
    result = []
    for rev, doc, domain in db.execute(stmt):
        previous = db.get(Revision, rev.parent) if rev.parent else None
        if previous and not db.scalar(select(Document.id).where(Document.id == previous.document_id,
                *access.conditions(scope, 'manage'), *access.conditions(scope))):
            previous = None
        events = db.scalars(select(PublicationEvent).filter_by(revision=rev.id).order_by(PublicationEvent.id)).all()
        result.append(dict(id=rev.id, domain=domain.code, title=rev.title, version=rev.version,
            valid_to=rev.valid_to, expired=bool(rev.valid_to and rev.valid_to < access.today()),
            source=rev.source, status=rev.status, author=rev.author, created=rev.created, events=events,
            document_id=doc.id, fingerprint=rev.fingerprint, text='\n'.join(c['text'] for c in rev.snapshot),
            before='\n'.join(c['text'] for c in previous.snapshot) if previous else None))
    return result


@router.post('/revisions/{ident}')
def decide(ident: str, body: Decision, db: DB, scope=Depends(require_platform)):
    return publications.decide(db, scope, ident, body.action, body.reason)


@router.get('/usage')
def usage(db: DB, app: str = '', domain: str = '', request_id: str = '', scope=Depends(admin)):
    stmt = select(Call).where(Call.created >= now() - timedelta(hours=24))
    for field, value in ((Call.app, app), (Call.domain, domain), (Call.id, request_id)):
        if value:
            stmt = stmt.where(field == value)
    rows = db.scalars(stmt.order_by(Call.created.desc())).all()
    times = sorted(c.elapsed_ms for c in rows if c.elapsed_ms is not None)
    measured = [r for r in rows if r.degraded is not None]
    priced = [r.cost for r in rows if r.cost is not None]
    backlog = select(func.count(IngestJob.id)).join(Document, Document.id == IngestJob.document_id).join(
        Domain, Domain.kb_id == Document.kb_id).where(IngestJob.status.in_(['queued', 'running']))
    if domain:
        backlog = backlog.where(Domain.code == domain)
    fields = ('id', 'app', 'employee', 'domain', 'operation', 'created', 'status', 'policy', 'elapsed_ms',
              'outcome', 'cost', 'channels', 'degraded')
    return dict(count=len(rows), errors=sum(r.status >= 400 for r in rows), backlog=db.scalar(backlog),
        p95_ms=times[math.ceil(.95 * len(times)) - 1] if times else None,
        degradation=sum(r.degraded for r in measured) / len(measured) if measured else None,
        coverage=len(priced) / len(rows) if rows else None, known_cost=sum(priced) if priced else None,
        records=[{key: getattr(r, key) for key in fields} for r in rows[:200]])
