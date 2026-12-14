"""评测集与评测任务接口（真实计算检索与生成指标）。"""

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, defer

from app.api.deps import current_scope
from app.core.auth import AccessScope
from app.core.errors import ForbiddenError, NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import EvaluationCase, EvaluationRun, EvaluationSet, KnowledgeBase
from app.schemas.evaluation import (
    EvaluationRunOut,
    EvaluationRunRequest,
    EvaluationSetCreate,
    EvaluationSetOut,
)
from app.services.access import case_sources, eval_allowed, limited, visible_documents
from app.services.evaluation_jobs import enqueue_evaluation

router = APIRouter(prefix="/evaluation-sets", tags=["evaluation"])


def evaluator(scope=Depends(current_scope)):
    if not scope.is_admin and not limited(scope,'evaluate').kb_ids:
        raise ForbiddenError()
    return scope


def check_set(db,scope,set_id):
    if scope.is_admin:
        return
    item = db.get(EvaluationSet,set_id)
    if not item or not eval_allowed(scope,item.kb_ids):
        raise ForbiddenError()


class EvaluationCaseCreate(BaseModel):
    question: str = Field(min_length=1)
    expected_answer: str | None = None
    expected_docs: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    should_refuse: bool = False


@router.get("", summary="评测集列表")
def list_sets(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    counts = db.query(
        EvaluationCase.set_id.label("set_id"), func.count().label("case_count"),
        func.sum(case((EvaluationCase.should_refuse != 0, 1), else_=0)).label("refuse_count"),
    ).group_by(EvaluationCase.set_id).subquery()
    rows = db.query(EvaluationSet, counts.c.case_count, counts.c.refuse_count).outerjoin(
        counts, EvaluationSet.id == counts.c.set_id,
    ).order_by(EvaluationSet.created_at.desc()).all()
    kb_ids = {kb for item, _, _ in rows for kb in (item.kb_ids or [])}
    names = dict(db.query(KnowledgeBase.id, KnowledgeBase.name).filter(KnowledgeBase.id.in_(kb_ids)).all()) if kb_ids else {}
    items = []
    for item, case_count, refuse_count in rows:
        if not eval_allowed(scope,item.kb_ids):
            continue
        items.append({
            **EvaluationSetOut.model_validate(item).model_dump(),
            "kb_names": [names.get(kb, kb) for kb in (item.kb_ids or [])],
            "case_count": case_count or 0,
            "refuse_count": refuse_count or 0,
        })
    return items


@router.delete("/{set_id}", summary="删除评测集及其题目")
def delete_set(
    set_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    check_set(db,scope,set_id)
    if not db.get(EvaluationSet, set_id):
        raise NotFoundError("evaluation_set", set_id)
    db.query(EvaluationCase).filter(EvaluationCase.set_id == set_id).delete()
    db.query(EvaluationSet).filter(EvaluationSet.id == set_id).delete()
    db.commit()
    return {"deleted": set_id}


@router.delete("/cases/{case_id}", summary="删除评测用例")
def delete_case(
    case_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    if not db.get(EvaluationCase, case_id):
        raise NotFoundError("evaluation_case", case_id)
    check_set(db,scope,db.get(EvaluationCase,case_id).set_id)
    if case_id not in case_sources(db,scope,[case_id]):
        raise ForbiddenError()
    db.query(EvaluationCase).filter(EvaluationCase.id == case_id).delete()
    db.commit()
    return {"deleted": case_id}


@router.post("", response_model=EvaluationSetOut, status_code=201, summary="新建评测集")
def create_set(
    payload: EvaluationSetCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    if not eval_allowed(scope,payload.kb_ids):
        raise ForbiddenError()
    item = EvaluationSet(id=new_id("evalset"), **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return EvaluationSetOut.model_validate(item)


@router.get("/{set_id}/cases", summary="评测集题目")
def list_cases(
    set_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    check_set(db,scope,set_id)
    if not db.get(EvaluationSet, set_id):
        raise NotFoundError("evaluation_set", set_id)
    cases = db.query(EvaluationCase).filter(EvaluationCase.set_id == set_id).all()
    allowed = case_sources(db, scope, [c.id for c in cases])
    return [
        {
            "id": c.id, "question": c.question, "expected_answer": c.expected_answer,
            "expected_docs": c.expected_docs, "should_refuse": bool(c.should_refuse),
            "tags": c.tags,
        }
        for c in cases if c.id in allowed
    ]


@router.post("/{set_id}/cases", status_code=201, summary="新增评测用例")
def add_case(
    set_id: str,
    payload: EvaluationCaseCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    check_set(db,scope,set_id)
    if not db.get(EvaluationSet, set_id):
        raise NotFoundError("evaluation_set", set_id)
    case = EvaluationCase(
        id=new_id("case"), set_id=set_id,
        question=payload.question,
        expected_answer=payload.expected_answer,
        expected_docs=payload.expected_docs,
        tags=payload.tags,
        should_refuse=1 if payload.should_refuse else 0,
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return {
        "id": case.id, "set_id": set_id, "question": case.question,
        "expected_answer": case.expected_answer, "expected_docs": case.expected_docs,
        "should_refuse": bool(case.should_refuse), "tags": case.tags,
    }


@router.post("/runs", response_model=EvaluationRunOut, status_code=202, summary="提交后台评测")
def run(
    payload: EvaluationRunRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    check_set(db,scope,payload.set_id)
    eval_set = db.get(EvaluationSet, payload.set_id)
    if not eval_set:
        raise NotFoundError("evaluation_set", payload.set_id)
    if 'tiers' in scope.extra:
        ids = set(db.scalars(select(EvaluationCase.id).filter_by(set_id=eval_set.id)))
        if ids - case_sources(db, scope, ids).keys():
            raise ForbiddenError('评测集包含当前不可访问的来源，请联系负责人')
    run = enqueue_evaluation(db, eval_set, payload.config_snapshot.model_dump(exclude_none=True), scope.user_id)
    response.headers["Location"] = request.url_for("get_run_status", run_id=run.id).path
    return run


@router.get("/runs", response_model=list[EvaluationRunOut], summary="评测运行列表")
def list_runs(
    set_id: str | None = Query(None),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    query = db.query(EvaluationRun).options(defer(EvaluationRun.details))
    if not scope.is_admin:
        visible = [s.id for s in db.scalars(select(EvaluationSet)) if eval_allowed(scope,s.kb_ids)]
        query = query.filter(EvaluationRun.set_id.in_(visible))
    if set_id:
        query = query.filter(EvaluationRun.set_id == set_id)
    runs = query.order_by(EvaluationRun.created_at.desc()).limit(50).all()
    return [EvaluationRunOut.model_validate(r) for r in runs]


@router.get("/runs/{run_id}/status", response_model=EvaluationRunOut, summary="评测运行状态")
def get_run_status(
    run_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    run = db.get(EvaluationRun, run_id, options=(defer(EvaluationRun.details),))
    if run is None:
        raise NotFoundError("evaluation_run", run_id)
    check_set(db,scope,run.set_id)
    return run


@router.get("/runs/{run_id}", summary="评测运行明细")
def get_run(
    run_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(evaluator),
):
    run = db.get(EvaluationRun, run_id)
    if not run:
        raise NotFoundError("evaluation_run", run_id)
    check_set(db,scope,run.set_id)
    if not scope.is_admin:
        docs = {d for item in run.details or [] for d in item.get('document_ids',[])}
        if any('document_ids' not in item for item in run.details or []) or docs - visible_documents(db,scope,docs,'evaluate').keys():
            raise ForbiddenError()
    summary = EvaluationRunOut.model_validate(run)
    return {
        **summary.model_dump(),
        "metrics": {
            "recall_at_5": summary.recall_at_5, "mrr": summary.mrr, "hit_rate": summary.hit_rate,
            "faithfulness": summary.groundedness, "answer_relevancy": summary.answer_relevancy,
            "context_precision": summary.context_precision, "context_recall": summary.context_recall,
            "refusal_accuracy": summary.refusal_accuracy,
        },
        "details": run.details or [],
    }
