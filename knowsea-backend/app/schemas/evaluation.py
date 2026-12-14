"""评测集与评测任务的请求响应模型。"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluation_mode: Literal["retrieval", "end_to_end"] = "end_to_end"
    depth: Literal["fast", "standard", "deep"] | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)
    threshold: float | None = Field(default=None, ge=0, le=1)
    recall_depth: int | None = Field(default=None, ge=1, le=200)
    rerank_enabled: bool | None = None


class EvaluationRunRequest(BaseModel):
    set_id: str
    config_snapshot: EvaluationConfig = Field(default_factory=EvaluationConfig)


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
    created_at: datetime
    completed_cases: int | None = None
    error_message: str | None = None

    metric_stats: dict[str, dict[str, int | float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def hide_unavailable_metrics(self):
        completed = self.status == "completed"
        if completed:
            if self.completed_cases is None:
                self.completed_cases = self.case_count
            self.metric_stats = self.config_snapshot.get("metric_stats", {})
        else:
            self.duration_ms = None
        for field in (
            "recall_at_5", "mrr", "groundedness", "hit_rate", "answer_relevancy",
            "context_precision", "context_recall", "refusal_accuracy",
        ):
            if not completed or self.metric_stats.get(field, {}).get("count") == 0:
                setattr(self, field, None)
        return self
