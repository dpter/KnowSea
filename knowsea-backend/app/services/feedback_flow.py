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
    chunk_ids = [str(item.get("chunk_id")) for item in (feedback.citations or [])
                 if isinstance(item, dict) and item.get("chunk_id")]
    if not chunk_ids:
        return []
    document_of = dict(db.execute(
        select(Chunk.id, Chunk.document_id).where(Chunk.id.in_(chunk_ids))).all())
    return list(dict.fromkeys(document_of[c] for c in chunk_ids if c in document_of))[:limit]


def apply_update(db: Session, feedback: Feedback, payload, operator: str) -> list[tuple[str, str]]:
    """应用一次处理并提交；返回需要后台执行的入库任务 [(任务ID, 文档ID)]。"""
    if payload.backflow == "evalset":
        eval_set = db.get(EvaluationSet, payload.set_id or "")
        if not eval_set:
            raise NotFoundError("evaluation_set", payload.set_id or "")
        if feedback.eval_case_id:
            raise ConflictError("该反馈已转为评测用例", code="FEEDBACK_ALREADY_BACKFLOWED")
        case = EvaluationCase(
            id=new_id("case"), set_id=eval_set.id, question=feedback.question,
            # 纠错类反馈自带正确答案；没有填写时留空，由评测人员后续补充
            expected_answer=payload.expected_answer or (
                feedback.answer if feedback.feedback_type == "correct" else None),
            expected_docs=list(payload.expected_docs or cited_document_ids(db, feedback)),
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
    db.commit()

    # 重新入库与"重新处理文档"一致：每个文档一个任务；文档正在处理时跳过
    pending: list[tuple[str, str]] = []
    if payload.backflow == "document":
        from app.services.ingest import enqueue

        for document_id in document_ids:
            document = db.get(Document, document_id)
            if not document or document.active_job_id:
                continue
            try:
                job = enqueue(db, document, operator)
            except ConflictError:
                continue
            db.commit()
            db.refresh(job)
            pending.append((job.id, document.id))
    return pending


def summary(db: Session, kb_ids: list[str] | None) -> dict:
    """复核队列统计；kb_ids 为空列表表示没有可见知识库。"""
    stmt = select(Feedback)
    if kb_ids is not None:
        stmt = stmt.where(Feedback.kb_id.in_(kb_ids or [""]))
    items = db.scalars(stmt).all()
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
