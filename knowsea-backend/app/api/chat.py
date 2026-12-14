"""问答与反馈接口。"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import current_scope
from app.api.feedback import _serialize
from app.core.auth import AccessScope
from app.core.errors import ForbiddenError, NotFoundError
from app.db.base import get_db
from app.db.models import ChatMessage, ChatSession, Feedback, KnowledgeBase
from app.schemas.chat import ChatRequest, ChatResponse, FeedbackCreate
from app.services.chat import chat, create_feedback, message_order

router = APIRouter(prefix="/chat", tags=["chat"])


def _owns(scope: AccessScope, session: ChatSession) -> bool:
    """管理员可看全部；普通用户只能看自己的会话。"""
    return scope.is_admin or session.user == scope.username


@router.post("/completions", response_model=ChatResponse, summary="问答（含引用与拒答）")
def completions(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    if payload.session_id:
        _session(db, scope, payload.session_id)
    return chat(db, payload, access=scope)


@router.get("/sessions", summary="会话列表")
def list_sessions(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    query = db.query(ChatSession)
    if not scope.is_admin:
        query = query.filter(ChatSession.user == scope.username)
    sessions = query.order_by(ChatSession.created_at.desc()).all()
    return [{"id": s.id, "title": s.title, "user": s.user, "kb_id": s.kb_id,
             "created_at": s.created_at} for s in sessions]


@router.get("/sessions/page", summary="分页会话列表；可携带首轮问答摘要")
def session_page(
    page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    summary: bool = False, db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope),
):
    criteria = [] if scope.is_admin else [ChatSession.user == scope.username]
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
                                 answer.token, answer.latency_ms, answer.feedback, KnowledgeBase.name)
                          .select_from(ChatSession).outerjoin(question, question.id == first("user"))
                          .outerjoin(answer, answer.id == first("assistant"))
                          .outerjoin(KnowledgeBase, KnowledgeBase.id == ChatSession.kb_id)
                          .where(ChatSession.id.in_(items), *criteria))
        for ident, content, refs, model, token, latency, feedback, name in rows:
            items[ident].update(question=content or items[ident]["title"], hits=len(refs or []),
                                model=model, token=token, latency_ms=latency, feedback=feedback, kb_name=name)
    return {"items": list(items.values()), "page": page, "size": size, "total": total}


def _session(db: Session, scope: AccessScope, session_id: str) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if not session:
        raise NotFoundError("session", session_id)
    if not _owns(scope, session):
        raise ForbiddenError("无权访问该会话")
    return session


@router.get("/sessions/{session_id}/messages", summary="会话消息")
def list_messages(
    session_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    session = _session(db, scope, session_id)
    msgs = (db.query(ChatMessage).filter(ChatMessage.session_id == session_id)
            .order_by(*message_order()).all())
    return [
        {
            "id": m.id, "role": m.role, "content": m.content,
            "citations": m.citations, "model": m.model,
            "token": m.token, "latency_ms": m.latency_ms,
            "confidence": m.confidence, "trace": m.trace or [],
            "refuse_reason": m.refuse_reason,
            "feedback": m.feedback, "created_at": m.created_at,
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
    return [_serialize(f) for f in items]
