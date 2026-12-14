"""反馈闭环：待复核 → 人工判定 → 回流（转评测集 / 重新入库文档）→ 完成或忽略。

反馈本身只是线索。这里不改知识内容，只记录处理结论，并把选定的回流动作交给对应模块执行：
  - 转评测集：把问题和纠正后的答案写成一条评测用例，之后的回归评测会覆盖它；
  - 重新入库文档：让答案引用到的文档重新走一遍入库（改完切片或切分策略后使用）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.utils import new_id
from app.db.models import Chunk, Document, EvaluationCase, EvaluationSet, Feedback

TERMINAL = ("backflowed", "ignored")


def cited_document_ids(db: Session, feedback: Feedback, limit: int = 3) -> list[str]:
    """答案引用过的文档，按引用顺序去重。"""
    # 新消息保留文档 ID，切片重建后仍然有效；旧引用才按切片反查。
    refs = [ref for ref in feedback.citations or [] if isinstance(ref, dict)]
    legacy = [ref["chunk_id"] for ref in refs if ref.get("chunk_id") and not ref.get("document_id")]
    lookup = dict(db.execute(select(Chunk.id, Chunk.document_id).where(Chunk.id.in_(legacy))).all()) if legacy else {}
    ids = [ref.get("document_id") or lookup.get(ref.get("chunk_id")) for ref in refs]
    return list(dict.fromkeys(doc_id for doc_id in ids if doc_id))[:limit]


def apply_update(db: Session, feedback: Feedback, payload, operator: str, *, actor=None) -> list[tuple[str, str]]:
    """应用一次处理并提交；返回需要后台执行的入库任务 [(任务ID, 文档ID)]。"""
    if payload.backflow == "evalset":
        eval_set = db.get(EvaluationSet, payload.set_id or "")
        if not eval_set:
            raise NotFoundError("evaluation_set", payload.set_id or "")
        if feedback.eval_case_id:
            raise ConflictError("该反馈已转为评测用例", code="FEEDBACK_ALREADY_BACKFLOWED")
        expected = (payload.expected_answer or "").strip() or None
        if feedback.feedback_type == "correct" and not payload.should_refuse and not expected:
            raise BadRequestError("请先确认并填写正确答案", code="EXPECTED_ANSWER_REQUIRED")
        case = EvaluationCase(
            id=new_id("case"), set_id=eval_set.id, question=feedback.question,
            expected_answer=None if payload.should_refuse else expected,
            expected_docs=[] if payload.should_refuse else list(payload.expected_docs or cited_document_ids(db, feedback)),
            tags=["来自反馈", feedback.feedback_type, payload.issue_type or feedback.issue_type or "未分类"],
            should_refuse=1 if payload.should_refuse else 0,
        )
        db.add(case)
        feedback.eval_case_id = case.id
        feedback.backflow_target, feedback.status = "evalset", "backflowed"
    elif payload.backflow == "document":
        document_ids = list(payload.document_ids or cited_document_ids(db, feedback))
        if not document_ids:
            raise BadRequestError("该反馈的答案没有引用任何文档，无法重新入库", code="NO_CITED_DOCUMENT")
        feedback.backflow_target, feedback.status = "document", "backflowed"
    elif payload.status:
        feedback.status = payload.status

    if payload.issue_type:
        feedback.issue_type = payload.issue_type
    if payload.priority:
        feedback.priority = payload.priority
    if payload.resolution is not None:
        feedback.resolution = payload.resolution.strip()[:1000] or None
    if feedback.status == "processing" and not feedback.handler:
        feedback.handler = operator
    if feedback.status in TERMINAL:
        feedback.handler = feedback.handler or operator
        feedback.handled_at = datetime.now(timezone.utc).replace(tzinfo=None)
        if feedback.status == "ignored":
            feedback.backflow_target = None
        elif not feedback.backflow_target:
            feedback.backflow_target = "manual"  # 线下已处理，系统内只留记录

    # 重新入库与"重新处理文档"一致：每个文档一个任务；文档正在处理时跳过
    pending: list[tuple[str, str]] = []
    if payload.backflow == "document":
        from app.services.ingest import enqueue

        for document_id in document_ids:
            document = db.get(Document, document_id)
            if not document or document.active_job_id or document.status in ("inactive", "deleted"):
                continue
            try:
                job = enqueue(db, document, operator, actor=actor)
            except ConflictError:
                continue
            pending.append((job.id, document.id))
        if not pending:
            raise ConflictError("没有可重新入库的文档，请检查文档状态或稍后重试", code="NO_AVAILABLE_DOCUMENT")
    # 反馈状态和已排队的任务一起提交，不能先标为已回流再发现没有任务。
    db.commit()
    return pending


def summary(db: Session, kb_ids: list[str] | None, scope=None) -> dict:
    """复核队列统计；kb_ids 为空列表表示没有可见知识库。"""
    stmt = select(Feedback)
    if kb_ids is not None:
        stmt = stmt.where(Feedback.kb_id.in_(kb_ids or [""]))
    items = db.scalars(stmt).all()
    if scope:
        from app.services.access import reviewable
        items = reviewable(db,scope,items)
    week_ago = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=7)
    by_issue: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for item in items:
        if item.status == "pending":
            by_type[item.feedback_type] = by_type.get(item.feedback_type, 0) + 1
            if item.issue_type:
                by_issue[item.issue_type] = by_issue.get(item.issue_type, 0) + 1
    return {
        "total": len(items),
        "pending": sum(1 for f in items if f.status == "pending"),
        "processing": sum(1 for f in items if f.status == "processing"),
        "backflowed": sum(1 for f in items if f.status == "backflowed"),
        "ignored": sum(1 for f in items if f.status == "ignored"),
        "backflowed_7d": sum(1 for f in items if f.status == "backflowed"
                             and f.handled_at and f.handled_at >= week_ago),
        "high_priority": sum(1 for f in items if f.status in ("pending", "processing") and f.priority == "高"),
        "by_issue_type": by_issue,
        "pending_by_type": by_type,
        "by_channel": {
            "evalset": sum(1 for f in items if f.backflow_target == "evalset"),
            "document": sum(1 for f in items if f.backflow_target == "document"),
            "manual": sum(1 for f in items if f.backflow_target == "manual"),
        },
    }
