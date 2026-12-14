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
    config_snapshot: dict = Field(default_factory=dict)
    # 历史记录可能有 NULL（早期版本没写全指标），容忍后前端才能列出完整历史
    recall_at_5: float | None = None
    mrr: float | None = None
    groundedness: float | None = None
    hit_rate: float | None = None
    answer_relevancy: float | None = None
    context_precision: float | None = None
    context_recall: float | None = None
    refusal_accuracy: float | None = None
    case_count: int | None = None
    duration_ms: int | None = None
    status: str
