"""检索模型策略按数据库会话读取；只在新入库批次或检索开始前应用。"""
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import ModelTuning


def embedding_batch(db: Session) -> int:
    tuning = db.get(ModelTuning, "embedding", populate_existing=True)
    return tuning.batch_size if tuning else 5


def rerank_policy(db: Session) -> tuple[bool, int]:
    tuning = db.get(ModelTuning, "rerank", populate_existing=True)
    if not tuning:
        return settings.rerank_enabled, settings.rerank_batch_size
    return settings.rerank_enabled and tuning.enabled, tuning.batch_size
