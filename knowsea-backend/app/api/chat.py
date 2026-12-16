"""问答与反馈接口。"""

import json
import logging

from anyio import to_thread
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import current_scope
from app.api.feedback import _serialize
from app.core.auth import AccessScope
from app.core.errors import APIError, BadRequestError, ForbiddenError, NotFoundError
from app.db.base import get_db
from app.db.models import ChatMessage, ChatSession, DeletedSession, Favorite, Feedback, KnowledgeBase
from app.schemas.chat import ChatRequest, ChatResponse, FeedbackCreate, SessionRename
from app.services import access as acl
from app.services.chat import chat, chat_steps, create_feedback, message_order

router = APIRouter(prefix="/chat", tags=["chat"])


def _owns(scope: AccessScope, session: ChatSession) -> bool:
    """启用组织权限后，所有角色均只能看自己的会话。"""
    return scope.is_admin or session.user == scope.username


@router.post("/completions", response_model=ChatResponse, summary="问答（含引用与拒答）")
def completions(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    return chat(db, payload, access=_chat_scope(db, scope, payload))


def _chat_scope(db, scope, payload):
    if payload.session_id:
        _session(db, scope, payload.session_id)
    for kb_id in payload.knowledge_base_ids:
        acl.require(scope,'ask',kb_id)
    if not payload.knowledge_base_ids and not acl.can(scope,'ask') and not acl.limited(scope,'ask').kb_ids:
        raise ForbiddenError()
    return acl.limited(scope, 'ask')


def _advance(steps):
    try:
        return next(steps)
    except StopIteration as done:
        return done.value


@router.post("/completions/stream", summary="增量回答；最后一行返回已提交的完整结果")
def stream_chat(payload: ChatRequest, request: Request, db: Session = Depends(get_db),
                scope: AccessScope = Depends(current_scope)):
    access = _chat_scope(db, scope, payload)
    steps = chat_steps(db, payload, access)

    async def events():
        try:
            while not await request.is_disconnected():
                # 串行推进，断开时关闭生成器及上游 HTTP 流，不另起后台写库任务。
                value = await to_thread.run_sync(_advance, steps)
                if isinstance(value, ChatResponse):
                    yield json.dumps({"result": value.model_dump(mode='json')}, ensure_ascii=False) + "\n"
                    return
                if value is not None:
                    yield json.dumps({"delta": value}, ensure_ascii=False) + "\n"
        except APIError as exc:
            yield json.dumps({"error": exc.message}) + "\n"
        except Exception:
            logging.getLogger(__name__).exception("问答生成异常")
            yield json.dumps({"error": "回答生成失败，请稍后重试"}) + "\n"
        finally:
            steps.close()

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _active():
    return ChatSession.id.not_in(select(DeletedSession.session_id))


def _matching_sessions(db, scope, keyword):
    # 只允许在当前用户仍能查看的回答中匹配；不能通过搜索判断已撤权的正文。
    match = ChatMessage.content.contains(keyword, autoescape=True)
    query = select(ChatMessage.session_id).where(match)
    if 'tiers' in scope.extra:
        candidates = db.execute(select(ChatMessage.id, ChatMessage.model).join(ChatSession).where(
            _active(), ChatSession.user == scope.username, ChatMessage.role == 'assistant', match)).all()
        visible = acl.origins(db, scope, [r.id for r in candidates])
        readable = acl.origins(db, scope, [r.id for r in candidates if r.model == 'fallback-echo'], 'read')
        ids = [r.id for r in candidates if r.id in visible and (r.model != 'fallback-echo' or r.id in readable)]
        query = query.where(or_(ChatMessage.role == 'user', ChatMessage.id.in_(ids)))
    return or_(ChatSession.title.contains(keyword, autoescape=True), ChatSession.id.in_(query))


@router.get("/sessions", summary="会话列表")
def list_sessions(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    query = db.query(ChatSession).filter(_active())
    if not scope.is_admin:
        query = query.filter(ChatSession.user == scope.username)
    sessions = query.order_by(ChatSession.created_at.desc()).all()
    return [{"id": s.id, "title": s.title, "user": s.user, "kb_id": s.kb_id,
             "created_at": s.created_at} for s in sessions]


@router.get("/sessions/page", summary="分页会话列表；可携带首轮问答摘要")
def session_page(
    page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    summary: bool = False, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope),
    keyword: str = '',
):
    criteria = [_active()]
    if not scope.is_admin:
        criteria.append(ChatSession.user == scope.username)
    if keyword.strip():
        criteria.append(_matching_sessions(db, scope, keyword.strip()))
    total = db.scalar(select(func.count()).select_from(ChatSession).where(*criteria))
    stmt = select(ChatSession).where(*criteria).order_by(ChatSession.created_at.desc(), ChatSession.id.desc())
    sessions = db.scalars(stmt.offset((page - 1) * size).limit(size)).all()
    items = {s.id: {"id": s.id, "title": s.title, "kb_id": s.kb_id, "created_at": s.created_at}
             for s in sessions}
    if summary and items:
        # 先在当前页内按历史消息相同的顺序取首问/首答 ID，再回表；不拉取整段历史或轨迹。
        def first(role):
            return (select(ChatMessage.id).where(ChatMessage.session_id == ChatSession.id,
                                                ChatMessage.role == role)
                    .order_by(*message_order()).limit(1).correlate(ChatSession).scalar_subquery())

        question, answer = aliased(ChatMessage), aliased(ChatMessage)
        rows = db.execute(select(ChatSession.id, question.content, answer.citations, answer.model,
                                 answer.token, answer.latency_ms, answer.feedback, KnowledgeBase.name, answer.id)
                          .select_from(ChatSession).outerjoin(question, question.id == first("user"))
                          .outerjoin(answer, answer.id == first("assistant"))
                          .outerjoin(KnowledgeBase, KnowledgeBase.id == ChatSession.kb_id)
                          .where(ChatSession.id.in_(items), *criteria))
        rows = rows.all()
        visible = acl.origins(db,scope,[r[-1] for r in rows],'read') if 'tiers' in scope.extra else {}
        for ident, content, refs, model, token, latency, feedback, name, aid in rows:
            if 'tiers' in scope.extra and aid not in visible:
                items[ident].update(question=content, hits=0, kb_name=None, kb_id=None)
                continue
            items[ident].update(question=content or items[ident]["title"], hits=len(refs or []),
                                model=model, token=token, latency_ms=latency, feedback=feedback, kb_name=name)
    return {"items": list(items.values()), "page": page, "size": size, "total": total}


def _session(db: Session, scope: AccessScope, session_id: str) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if not session or db.get(DeletedSession, session_id):
        raise NotFoundError("session", session_id)
    if not _owns(scope, session):
        raise ForbiddenError("无权访问该会话")
    return session


@router.patch("/sessions/{session_id}")
def rename_session(session_id: str, payload: SessionRename, db: Session = Depends(get_db),
                   scope: AccessScope = Depends(current_scope)):
    session = _session(db, scope, session_id)
    if not payload.title.strip():
        raise BadRequestError("会话标题不能为空")
    session.title = payload.title.strip()
    db.commit()
    return {"title": session.title}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    _session(db, scope, session_id)
    db.add(DeletedSession(session_id=session_id))
    db.execute(delete(Favorite).where(Favorite.message_id.in_(
        select(ChatMessage.id).where(ChatMessage.session_id == session_id))))
    db.commit()
    return {"deleted": session_id}


@router.put("/sessions/{session_id}/favorites/{message_id}")
def favorite(session_id: str, message_id: str, enabled: bool, db: Session = Depends(get_db),
             scope: AccessScope = Depends(current_scope)):
    session = _session(db, scope, session_id)
    msg = db.get(ChatMessage, message_id)
    if not msg or msg.session_id != session.id or msg.role != 'assistant':
        raise NotFoundError('message', message_id)
    item = db.get(Favorite, (scope.username, message_id))
    if enabled and not item:
        if 'tiers' in scope.extra and not _visible_answer(db, scope, msg):
            raise ForbiddenError()
        db.add(Favorite(username=scope.username, message_id=message_id))
    elif not enabled and item:
        db.delete(item)
    db.commit()
    return {"favorite": enabled}


def _visible_answer(db, scope, msg):
    return (msg.id in acl.origins(db, scope, [msg.id]) and
            (msg.model != 'fallback-echo' or msg.id in acl.origins(db, scope, [msg.id], 'read')))


@router.get("/favorites")
def favorites(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
              db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    query = (select(ChatSession, ChatMessage).join(ChatMessage, ChatMessage.session_id == ChatSession.id)
             .join(Favorite, Favorite.message_id == ChatMessage.id).where(_active(), Favorite.username == scope.username))
    if not scope.is_admin:
        query = query.where(ChatSession.user == scope.username)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(Favorite.created_at.desc(), Favorite.message_id.desc())
                      .offset((page - 1) * size).limit(size)).all()
    ids = [msg.id for _, msg in rows]
    visible = acl.origins(db, scope, ids) if 'tiers' in scope.extra else ids
    readable = acl.origins(db, scope, ids, 'read') if 'tiers' in scope.extra else ids
    items = [{"id": msg.id, "session_id": session.id, "title": session.title,
              "excerpt": msg.content[:120] if msg.id in visible and (msg.model != 'fallback-echo' or msg.id in readable)
              else "知识访问权限已变化或原修订不可核验，该回答暂不可查看。"} for session, msg in rows]
    return {"items": items, "page": page, "size": size, "total": total}


@router.get("/sessions/{session_id}/messages", summary="会话消息")
def list_messages(
    session_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    session = _session(db, scope, session_id)
    msgs = (db.query(ChatMessage).filter(ChatMessage.session_id == session_id)
            .order_by(*message_order()).all())
    starred = set(db.scalars(select(Favorite.message_id).join(ChatMessage).where(
        Favorite.username == scope.username, ChatMessage.session_id == session_id)))
    restricted = 'tiers' in scope.extra
    ids = [m.id for m in msgs if m.role == 'assistant']
    visible = acl.origins(db,scope,ids) if restricted else {}
    readable = acl.origins(db,scope,ids,'read') if restricted else {}
    return [
        {
            "id": m.id, "role": m.role,
            "source_verifiable": m.id in visible if restricted and m.role == 'assistant' else None,
            "content": ("知识访问权限已变化或原修订不可核验，该回答暂不可查看。" if restricted and m.role == 'assistant'
                        and (m.id not in visible or (m.model == "fallback-echo" and m.id not in readable)) else m.content),
            "citations": m.citations if not restricted or (m.id in visible and m.id in readable) else [], "model": m.model,
            "token": m.token, "latency_ms": m.latency_ms,
            "confidence": m.confidence, "trace": (m.trace or []) if not restricted or (m.id in visible and m.id in readable) else [],
            "refuse_reason": m.refuse_reason,
            "favorite": m.id in starred, "feedback": m.feedback, "created_at": m.created_at,
            "kb_id": m.kb_id if m.turn_no is not None else session.kb_id,
        }
        for m in msgs
    ]


@router.post("/feedback", status_code=201, summary="提交反馈（只记录，不改知识）")
def submit_feedback(
    payload: FeedbackCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    if payload.session_id:
        _session(db, scope, payload.session_id)
    if payload.message_id and 'tiers' in scope.extra and payload.message_id not in acl.origins(db,scope,[payload.message_id]):
        raise ForbiddenError()
    if payload.kb_id:
        acl.require(scope,'ask',payload.kb_id)
    item = create_feedback(db, payload)
    return {"id": item.id, "status": item.status, "priority": item.priority}


@router.get("/feedback", summary="反馈列表（待复核队列）")
def list_feedback(
    status: str | None = Query(None, description="按状态过滤，多个用逗号分隔；不传返回全部"),
    issue_type: str | None = Query(None),
    priority: str | None = Query(None),
    kb_id: str | None = Query(None),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    scope = acl.limited(scope, "review")
    query = db.query(Feedback)
    if not scope.is_admin:
        # 普通用户只看自己可见知识库的反馈
        if scope.kb_ids is not None:
            query = query.filter(Feedback.kb_id.in_(scope.kb_ids or [""]))
    if status:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        if wanted:
            query = query.filter(Feedback.status.in_(wanted))
    if issue_type:
        query = query.filter(Feedback.issue_type == issue_type)
    if priority:
        query = query.filter(Feedback.priority == priority)
    if kb_id:
        query = query.filter(Feedback.kb_id == kb_id)
    items = query.order_by(Feedback.created_at.desc()).all()
    return [_serialize(f) for f in acl.reviewable(db,scope,items)]
