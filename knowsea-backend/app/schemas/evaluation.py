"""评测集与评测任务的请求响应模型。"""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class EvaluationSetCreate(BaseModel):
    name: str
    version: str = "V1.0"
    kb_ids: list[str] = Field(default_factory=list)
    owner: Optional[str] = None


class EvaluationSetOut(ORMModel):
    id: str
    name: str
    version: str
    kb_ids: list
    owner: Optional[str]
    status: str
    created_at: datetime


class EvaluationRunRequest(BaseModel):
    set_id: str
    config_snapshot: dict[str, Any] = Field(default_factory=dict)


class EvaluationRunOut(ORMModel):
    id: str
    set_id: str
    config_snapshot: dict
    recall_at_5: float
    mrr: float
    groundedness: float
    hit_rate: float = 0.0
    answer_relevancy: float = 0.0
    context_precision: float = 0.0
    context_recall: float = 0.0
    refusal_accuracy: float = 0.0
    case_count: int = 0
    duration_ms: int = 0
    status: str
