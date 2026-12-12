"""问答与反馈接口。"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import ChatMessage, ChatSession, Feedback
from app.schemas.chat import ChatRequest, ChatResponse, FeedbackCreate
from app.services.chat import chat, create_feedback

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/completions", response_model=ChatResponse, summary="问答（含引用与拒答）")
def completions(payload: ChatRequest, db: Session = Depends(get_db)):
    return chat(db, payload)


@router.get("/sessions", summary="会话列表")
def list_sessions(db: Session = Depends(get_db)):
    sessions = db.query(ChatSession).order_by(ChatSession.created_at.desc()).all()
    return [{"id": s.id, "title": s.title, "user": s.user, "kb_id": s.kb_id} for s in sessions]


@router.get("/sessions/{session_id}/messages", summary="会话消息")
def list_messages(session_id: str, db: Session = Depends(get_db)):
    if not db.get(ChatSession, session_id):
        from app.core.errors import NotFoundError
        raise NotFoundError("session", session_id)
    msgs = db.query(ChatMessage).filter(ChatMessage.session_id == session_id).all()
    return [
        {
            "id": m.id, "role": m.role, "content": m.content,
            "citations": m.citations, "model": m.model,
            "token": m.token, "latency_ms": m.latency_ms,
            "feedback": m.feedback,
        }
        for m in msgs
    ]


@router.post("/feedback", status_code=201, summary="提交反馈（只记录，不改知识）")
def submit_feedback(payload: FeedbackCreate, db: Session = Depends(get_db)):
    item = create_feedback(db, payload)
    return {"id": item.id, "status": item.status, "priority": item.priority}


@router.get("/feedback", summary="反馈列表（待复核队列）")
def list_feedback(db: Session = Depends(get_db)):
    items = db.query(Feedback).order_by(Feedback.created_at.desc()).all()
    return [
        {
            "id": f.id, "source": f.source, "question": f.question,
            "feedback_type": f.feedback_type, "issue_type": f.issue_type,
            "priority": f.priority, "status": f.status, "kb_id": f.kb_id,
        }
        for f in items
    ]
