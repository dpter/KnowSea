"""反馈闭环接口：处理反馈、回流到评测集或重新入库文档，以及队列统计。

列表与提交仍在 app.api.chat；这里的写操作仅限管理员。
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_scope, require_admin
from app.core.auth import AccessScope
from app.core.errors import BadRequestError, NotFoundError
from app.db.base import get_db
from app.db.models import Feedback, KnowledgeBase
from app.services import feedback_flow
from app.services.ingest import process_document

router = APIRouter(prefix="/chat/feedback", tags=["feedback"])


class FeedbackUpdate(BaseModel):
    """一次处理：可只改分类和优先级，也可指定回流动作。"""

    status: Optional[Literal["processing", "backflowed", "ignored"]] = Field(
        default=None, description="不传时由回流动作决定")
    issue_type: Optional[str] = Field(default=None, max_length=64, description="人工判定：缺资料/资料过期/切片质量差/检索没召回/模型答错/问题歧义/确实无法回答")
    priority: Optional[Literal["高", "中", "低"]] = None
    resolution: Optional[str] = Field(default=None, max_length=1000, description="处理说明：做了什么")
    backflow: Optional[Literal["evalset", "document"]] = Field(
        default=None, description="回流动作：evalset 转为评测用例 / document 重新入库引用到的文档")
    set_id: Optional[str] = Field(default=None, description="转评测集时的目标评测集")
    expected_answer: Optional[str] = Field(default=None, max_length=4000, description="转评测集时的正确答案")
    expected_docs: Optional[list[str]] = Field(default_factory=list, description="转评测集时的期望命中文档；不传取答案引用到的文档")
    should_refuse: bool = Field(default=False, description="转评测集时是否标记为应拒答")
    document_ids: Optional[list[str]] = Field(default_factory=list, description="重新入库的文档；不传取答案引用到的文档")


def _serialize(f: Feedback) -> dict:
    return {
        "id": f.id, "source": f.source, "question": f.question, "answer": f.answer,
        "message_id": f.message_id, "correction": f.correction,
        "citations": f.citations or [], "feedback_type": f.feedback_type, "issue_type": f.issue_type,
        "priority": f.priority, "status": f.status, "kb_id": f.kb_id, "handler": f.handler,
        "resolution": f.resolution, "backflow_target": f.backflow_target, "eval_case_id": f.eval_case_id,
        "handled_at": f.handled_at, "created_at": f.created_at,
    }


def _visible_kb_ids(scope: AccessScope) -> list[str] | None:
    return None if scope.is_admin else list(scope.kb_ids or [])


@router.get("/stats", summary="复核队列统计")
def stats(db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    names = {kb.id: kb.name for kb in db.query(KnowledgeBase).all()}
    return {**feedback_flow.summary(db, _visible_kb_ids(scope)), "kb_names": names}


@router.patch("/{feedback_id}", summary="处理反馈：分类、认领、回流或忽略")
def update(
    feedback_id: str,
    payload: FeedbackUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(require_admin),
):
    feedback = db.get(Feedback, feedback_id)
    if not feedback:
        raise NotFoundError("feedback", feedback_id)
    if not any((payload.backflow, payload.status, payload.issue_type, payload.priority,
                payload.resolution is not None)):
        raise BadRequestError("没有需要更新的内容", code="EMPTY_UPDATE")
    pending = feedback_flow.apply_update(db, feedback, payload, scope.username or scope.user_id)
    for job_id, document_id in pending:
        background_tasks.add_task(process_document, job_id, document_id)
    db.refresh(feedback)
    return {**_serialize(feedback), "started_jobs": [{"job_id": j, "document_id": d} for j, d in pending]}
