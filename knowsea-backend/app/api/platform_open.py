"""平台开放接口：应用委托与实时用户授权取交集；仅存摘要及证据指针。"""
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.api.platform import Code
from app.core.config import settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.leases import now
from app.db.models import Feedback, KnowledgeBase, User
from app.db.platform import Application, Call, Delegation, Domain, Evidence, FeedbackEvent, Grant
from app.db.platform_schema import begin_write, platform_enabled
from app.services import access, clauses
from app.services.publications import digest
from app.services.retrieval import retriever

ERRORS = {401: ('UNAUTHORIZED', '身份验证失败'), 403: ('FORBIDDEN', '无检索权限'),
          422: ('VALIDATION_ERROR', '请求参数不符合要求'), 429: ('QUOTA_EXCEEDED', '请求超出额度'),
          503: ('SERVICE_UNAVAILABLE', '服务暂不可用')}
logger = logging.getLogger(__name__)


def error(request, status):
    code, message = ERRORS[status]
    return JSONResponse({'request_id': request.state.request_id, 'error': {'code': code, 'message': message}},
                        status_code=status, headers={'Cache-Control': 'no-store'})


class PublicRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            if not platform_enabled() or not settings.platform_open:
                return error(request, 503)
            try:
                result = await handler(request)
                result.headers['Cache-Control'] = 'no-store'
                return result
            except RequestValidationError:
                db = getattr(request.state, 'platform_db', None)
                if db is not None:
                    try:
                        await run_in_threadpool(invalid_request, db, request, self.name)
                    except Exception:
                        return error(request, 503)
                return error(request, 422)
            except Exception:
                logger.error('开放请求异常 %s', request.state.request_id)
                return error(request, 503)
        return handle


router = APIRouter(prefix='/open/v1', route_class=PublicRoute, tags=['open-v1'])


def platform_db(request: Request, db=Depends(get_db)):
    # 记录校验失败时也不读取、保存错误输入。使用请求会话，避免另开业务库连接。
    request.state.platform_db = db
    return db


def invalid_request(db, request, operation):
    log = Call(id=request.state.request_id, app='', employee='', domain='', operation=operation,
               policy='', digest='', status=422, outcome=ERRORS[422][0], elapsed_ms=None)
    try:
        verify_identity(db, request, log)
    except (Rejected, ForbiddenError, UnauthorizedError):
        pass
    db.add(log)
    db.commit()


class Search(BaseModel):
    model_config = ConfigDict(extra='forbid')
    domain: Code
    query: str = Field(min_length=1, max_length=512, pattern=r'\S')


class Report(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(pattern=r'^req-[A-Za-z0-9_-]{8,64}$')
    event_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    kind: Literal['like', 'dislike', 'miss', 'correct']


class Rejected(Exception):
    def __init__(self, status):
        self.status = status


def check(ok, status=403):
    if not ok:
        raise Rejected(status)


def verify_identity(db, request, log, *, lock=True):
    scheme, _, value = request.headers.get('Authorization', '').partition(' ')
    check(scheme.lower() == 'bearer' and value, 401)
    ticket = db.get(Delegation, hashlib.sha256(value.encode()).hexdigest())
    check(ticket and ticket.expires > now(), 401)
    log.app, log.employee = ticket.app, ticket.employee
    client = db.get(Application, ticket.app, with_for_update=lock, populate_existing=True)
    check(client and client.active and ticket.employee in client.members)
    check(client.epoch == ticket.epoch, 401)
    scope = access.resolve(db, db.get(User, ticket.employee))
    check(scope.extra.get('revision') == ticket.revision, 401)
    return scope, client


def authorize(db, scope, client, name, op, *, lock=True):
    domain = db.get(Domain, name, with_for_update=lock, populate_existing=True)
    grant = db.get(Grant, (client.code, name, op))
    check(domain and domain.active and grant and grant.valid_to >= access.today())
    kb = db.get(KnowledgeBase, domain.kb_id)
    check(kb and kb.status == 'active')
    if op != 'feedback':
        check(access.can(scope, 'ask' if op == 'answers' else 'read', kb.id))
    if op == 'answers':
        check(settings.platform_answers, 503)
        check(domain.answer_mode == 'clauses')
    return domain


def snippet(ref, revision, part):
    item = dict(ref=ref, title=revision.title, version=revision.version, snippet=part['text'])
    if part['page'] and part['page'] > 0:
        item['page'] = part['page']
    if (part['section'] or '').strip():
        item['section'] = part['section']
    return item


def origin(db, log, payload):
    evidence = None
    if log.operation == 'evidence':
        evidence = db.get(Evidence, payload)
        check(evidence and evidence.role in ('returned', 'cited'))
        ident = evidence.call_id
    else:
        ident = payload.request_id
    parent = db.get(Call, ident)
    check(parent and parent.status == 200 and parent.app == log.app and parent.employee == log.employee
          and parent.operation in ('search', 'answers'))
    log.domain = parent.domain
    return parent, evidence


def follow_up(db, log, payload, scope, client, domain, parent, evidence):
    authorize(db, scope, client, domain.code, parent.operation)
    if evidence:
        rev, part = clauses.verified(db, scope, evidence.chunk_id, 'read', domain.kb_id, evidence.revision)
        return {'evidence': snippet(evidence.ref, rev, part)}, 'viewed'
    for e in db.scalars(select(Evidence).filter_by(call_id=parent.id).where(Evidence.role != 'candidate')):
        clauses.verified(db, scope, e.chunk_id, 'ask' if parent.operation == 'answers' else 'read',
                         domain.kb_id, e.revision)
    existing = db.get(FeedbackEvent, (parent.id, payload.event_id))
    if existing:
        check(existing.digest == log.digest, 422)
    else:
        fid = new_id('feedback', 32)
        db.add(Feedback(id=fid, source='api', question='业务调用 ' + parent.id, kb_id=domain.kb_id,
                        feedback_type=payload.kind, status='pending'))
        db.add(FeedbackEvent(call_id=parent.id, event_id=payload.event_id, digest=log.digest, feedback_id=fid))
    return {'accepted': True}, 'accepted'


def retrieve(db, log, payload, scope, domain, replay, result):
    answering = log.operation == 'answers'
    action = 'ask' if answering else 'read'
    ids = [domain.kb_id]
    log.channels = [r.name for r in result.routes]
    log.degraded = settings.vector_store != 'keyword' and 'keyword' in log.channels
    finding = clauses.extract(db, scope, ids, payload.query, result.chunks) if answering else None
    old = {(e.chunk_id, e.role, e.revision): e.ref for e in db.scalars(
        select(Evidence).filter_by(call_id=log.id))} if replay else {}
    items = []
    for chunk in result.chunks:
        rev, part = clauses.verified(db, scope, chunk.chunk_id, action, domain.kb_id)
        check(part['text'] == chunk.content, 503)
        roles = ['candidate']
        if not finding:
            roles.append('returned')
        else:
            if chunk in finding.used:
                roles.append('used')
            if chunk in finding.cited:
                roles.append('cited')
        for role in roles:
            if replay:
                ref = old.pop((chunk.chunk_id, role, rev.id), None)
                check(ref)
            else:
                ref = 'ev_' + secrets.token_urlsafe(20)
                db.add(Evidence(ref=ref, call_id=log.id, revision=rev.id, chunk_id=chunk.chunk_id, role=role))
            if role == 'returned':
                items.append(snippet(ref, rev, part))
            if role == 'cited' and access.can(scope, 'read', domain.kb_id):
                permission = db.get(Grant, (log.app, domain.code, 'evidence'))
                if not permission or permission.valid_to < access.today():
                    continue
                items.append(dict(ref=ref, title=rev.title, version=rev.version))
    check(not old)
    if finding:
        return dict(outcome=finding.outcome, answer=finding.text, citations=items), finding.outcome
    return dict(results=items), 'hit' if items else 'miss'


def check_quota(db, client, log):
    replay = (db.scalar(select(Call).filter_by(app=client.code, employee=log.employee, dedup=log.dedup))
              if log.dedup else None)
    if replay:
        check(replay.digest == log.digest, 422)
        check(replay.policy == log.policy)
    else:
        midnight = datetime.fromisoformat(access.today()) - timedelta(hours=8)
        count = db.scalar(select(func.count(Call.id)).where(Call.app == client.code,
                          Call.created >= midnight, Call.status == 200))
        check(count < client.quota, 429)
    return replay


def dispatch(request, db, operation, payload):
    start = time.perf_counter()
    raw = payload if isinstance(payload, str) else payload.model_dump()
    log = Call(id=request.state.request_id, app='', employee='', operation=operation,
               domain=getattr(payload, 'domain', ''), policy='', digest=digest([operation, raw]))
    try:
        related = operation in ('evidence', 'feedback')
        if related:
            begin_write(db)
        scope, client = verify_identity(db, request, log, lock=related)
        if operation == 'evidence':
            check(re.fullmatch(r'ev_[A-Za-z0-9_-]{16,64}', payload), 422)
        if related:
            parent, evidence = origin(db, log, payload)
        domain = authorize(db, scope, client, log.domain, operation, lock=related)
        log.policy = f"{client.epoch}:{domain.epoch}:{scope.extra['revision']}"
        key = request.headers.get('Idempotency-Key')
        if key is not None:
            check(re.fullmatch(r'[A-Za-z0-9_-]{1,64}', key), 422)
        if operation == 'feedback':
            key = digest([payload.request_id, payload.event_id])
        log.dedup = digest([operation, key]) if key else None
        replay = check_quota(db, client, log)
        if not related:
            # 先做只读预检。模型编码和向量库调用不持有应用/知识域写锁。
            answering = operation == 'answers'
            query = clauses.query(payload.query, [domain.kb_id], answering)
            result = retriever.search(db, query, access=access.limited(scope, 'ask' if answering else 'read'))
            # 等待期间发布版本、授权和配额均可能改变。锁内重读并复核每条证据。
            begin_write(db)
            scope, client = verify_identity(db, request, log)
            domain = authorize(db, scope, client, log.domain, operation)
            check(log.policy == f"{client.epoch}:{domain.epoch}:{scope.extra['revision']}")
            replay = check_quota(db, client, log)
        if replay:
            log.id = replay.id
        if related:
            data, outcome = follow_up(db, log, payload, scope, client, domain, parent, evidence)
        else:
            data, outcome = retrieve(db, log, payload, scope, domain, replay, result)
        db.expire_all()
        fresh, client = verify_identity(db, request, log)
        domain = authorize(db, fresh, client, log.domain, operation)
        check(log.policy == f"{client.epoch}:{domain.epoch}:{fresh.extra['revision']}")
        if not replay:
            log.status, log.outcome, log.cost = 200, outcome, 0.0  # 本地规则，无付费模型调用
            log.elapsed_ms = round((time.perf_counter() - start) * 1000)
            db.add(log)
        db.commit()
        request.state.request_id = log.id
        return dict(request_id=log.id, **data)
    except (Rejected, ForbiddenError, UnauthorizedError) as exc:
        status = exc.status if isinstance(exc, Rejected) else exc.status_code
    except Exception as exc:
        logger.error('平台请求失败 %s %s', request.state.request_id, type(exc).__name__)
        status = 503
    db.rollback()
    log.id, log.dedup, log.status, log.cost = request.state.request_id, None, status, None
    log.elapsed_ms, log.outcome = round((time.perf_counter() - start) * 1000), ERRORS[status][0]
    db.add(log)
    db.commit()
    return error(request, status)


@router.post('/search')
def search(request: Request, body: Search, db=Depends(platform_db)):
    return dispatch(request, db, 'search', body)


@router.post('/answers')
def answers(request: Request, body: Search, db=Depends(platform_db)):
    return dispatch(request, db, 'answers', body)


@router.get('/evidence/{ref}')
def evidence(request: Request, ref: str, db=Depends(platform_db)):
    return dispatch(request, db, 'evidence', ref)


@router.post('/feedback')
def feedback(request: Request, body: Report, db=Depends(platform_db)):
    return dispatch(request, db, 'feedback', body)
