"""评测集与评测任务接口（练手版：运行评测返回模拟指标）。"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import EvaluationCase, EvaluationRun, EvaluationSet
from app.schemas.evaluation import (
    EvaluationRunOut, EvaluationRunRequest, EvaluationSetCreate, EvaluationSetOut,
)

router = APIRouter(prefix="/evaluation-sets", tags=["evaluation"])


@router.get("", response_model=list[EvaluationSetOut], summary="评测集列表")
def list_sets(db: Session = Depends(get_db)):
    return [EvaluationSetOut.model_validate(s) for s in db.query(EvaluationSet).all()]


@router.post("", response_model=EvaluationSetOut, status_code=201, summary="新建评测集")
def create_set(payload: EvaluationSetCreate, db: Session = Depends(get_db)):
    item = EvaluationSet(id=new_id("evalset"), **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return EvaluationSetOut.model_validate(item)


@router.get("/{set_id}/cases", summary="评测集题目")
def list_cases(set_id: str, db: Session = Depends(get_db)):
    if not db.get(EvaluationSet, set_id):
        raise NotFoundError("evaluation_set", set_id)
    cases = db.query(EvaluationCase).filter(EvaluationCase.set_id == set_id).all()
    return [
        {
            "id": c.id, "question": c.question, "expected_answer": c.expected_answer,
            "expected_docs": c.expected_docs, "should_refuse": bool(c.should_refuse),
        }
        for c in cases
    ]


@router.post("/runs", response_model=EvaluationRunOut, status_code=201, summary="运行评测（模拟）")
def run_evaluation(payload: EvaluationRunRequest, db: Session = Depends(get_db)):
    if not db.get(EvaluationSet, payload.set_id):
        raise NotFoundError("evaluation_set", payload.set_id)
    run = EvaluationRun(
        id=new_id("run"), set_id=payload.set_id,
        config_snapshot=payload.config_snapshot,
        recall_at_5=0.924, mrr=0.846, groundedness=0.924, status="completed",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return EvaluationRunOut.model_validate(run)
