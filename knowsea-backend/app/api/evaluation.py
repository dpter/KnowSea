"""评测集与评测任务接口（真实计算检索与生成指标）。"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_scope, require_admin
from app.core.auth import AccessScope
from app.core.errors import NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import EvaluationCase, EvaluationRun, EvaluationSet
from app.schemas.evaluation import (
    EvaluationRunOut, EvaluationRunRequest, EvaluationSetCreate, EvaluationSetOut,
)
from app.services.evaluation import run_evaluation

router = APIRouter(prefix="/evaluation-sets", tags=["evaluation"])


class EvaluationCaseCreate(BaseModel):
    question: str = Field(min_length=1)
    expected_answer: str | None = None
    expected_docs: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    should_refuse: bool = False


@router.get("", response_model=list[EvaluationSetOut], summary="评测集列表")
def list_sets(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    return [EvaluationSetOut.model_validate(s) for s in db.query(EvaluationSet).all()]


@router.post("", response_model=EvaluationSetOut, status_code=201, summary="新建评测集")
def create_set(
    payload: EvaluationSetCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(require_admin),
):
    item = EvaluationSet(id=new_id("evalset"), **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return EvaluationSetOut.model_validate(item)


@router.get("/{set_id}/cases", summary="评测集题目")
def list_cases(
    set_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    if not db.get(EvaluationSet, set_id):
        raise NotFoundError("evaluation_set", set_id)
    cases = db.query(EvaluationCase).filter(EvaluationCase.set_id == set_id).all()
    return [
        {
            "id": c.id, "question": c.question, "expected_answer": c.expected_answer,
            "expected_docs": c.expected_docs, "should_refuse": bool(c.should_refuse),
            "tags": c.tags,
        }
        for c in cases
    ]


@router.post("/{set_id}/cases", status_code=201, summary="新增评测用例")
def add_case(
    set_id: str,
    payload: EvaluationCaseCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(require_admin),
):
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
    return {"id": case.id, "set_id": set_id, "question": case.question}


@router.post("/runs", response_model=EvaluationRunOut, status_code=201, summary="运行评测（真实计算）")
def run(
    payload: EvaluationRunRequest,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(require_admin),
):
    eval_set = db.get(EvaluationSet, payload.set_id)
    if not eval_set:
        raise NotFoundError("evaluation_set", payload.set_id)
    # 权限范围跟随运行者，评测看到的知识库与线上检索一致
    return run_evaluation(db, eval_set, payload.config_snapshot, access=scope)


@router.get("/runs", response_model=list[EvaluationRunOut], summary="评测运行列表")
def list_runs(
    set_id: str | None = Query(None),
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    query = db.query(EvaluationRun)
    if set_id:
        query = query.filter(EvaluationRun.set_id == set_id)
    runs = query.order_by(EvaluationRun.created_at.desc()).limit(50).all()
    return [EvaluationRunOut.model_validate(r) for r in runs]


@router.get("/runs/{run_id}", summary="评测运行明细")
def get_run(
    run_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    run = db.get(EvaluationRun, run_id)
    if not run:
        raise NotFoundError("evaluation_run", run_id)
    return {
        "id": run.id, "set_id": run.set_id, "status": run.status,
        "config_snapshot": run.config_snapshot, "case_count": run.case_count,
        "duration_ms": run.duration_ms,
        "metrics": {
            "recall_at_5": run.recall_at_5, "mrr": run.mrr, "hit_rate": run.hit_rate,
            "faithfulness": run.groundedness, "answer_relevancy": run.answer_relevancy,
            "context_precision": run.context_precision, "context_recall": run.context_recall,
            "refusal_accuracy": run.refusal_accuracy,
        },
        "details": run.details or [],
    }
