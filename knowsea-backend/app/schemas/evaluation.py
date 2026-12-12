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
    status: str
