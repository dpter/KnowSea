"""工作台指标聚合接口：给前端核心看板提供真实数据（从本库统计）。"""

from datetime import date, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.auth import AccessScope
from app.core.config import settings
from app.db.base import get_db
from app.db.models import ChatMessage, Chunk, Document, Feedback, KnowledgeBase
from app.db.publication import published_chunk

router = APIRouter(prefix="/workbench", tags=["workbench"])


@router.get("/overview", summary="核心看板指标")
def overview(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(require_admin),
) -> dict:
    kb_count = db.scalar(func.count(KnowledgeBase.id)) or 0
    doc_count = db.scalar(func.count(Document.id)) or 0
    chunk_count = db.scalar(select(func.count(Chunk.id)).select_from(Chunk).join(Document).where(published_chunk())) or 0

    # "今日"就真的只统计今天，别把历史总量当今日问答量。
    # 聚合走 SQL：全部 assistant 消息带 citations / trace 两个 JSON 字段，
    # 拉进内存求均值既慢又会在字段为 NULL 时直接 TypeError
    day_start = datetime.combine(date.today(), datetime.min.time())
    qa_count, avg_confidence, avg_latency = db.execute(
        select(func.count(ChatMessage.id),
               func.avg(ChatMessage.confidence),
               func.avg(ChatMessage.latency_ms))
        .where(ChatMessage.role == "assistant", ChatMessage.created_at >= day_start)
    ).one()

    likes = db.query(func.count(Feedback.id)).filter(Feedback.feedback_type == "like").scalar() or 0
    dislikes = db.query(func.count(Feedback.id)).filter(Feedback.feedback_type == "dislike").scalar() or 0
    # 没有反馈就如实回 null，不能填一个 94.1 冒充真实满意度
    satisfaction = round(likes / (likes + dislikes) * 100, 1) if likes + dislikes else None
    # 成本需要"真实 token 数 × 各模型单价"。token 现在已从接口 usage 取真值，
    # 但单价还没接进模型注册表，算不出来就如实回 null，不报假数
    cost = None

    return {
        "data": {
            "知识库数量": kb_count,
            "文档总数": f"{doc_count:,}",
            "切片总量": f"{chunk_count:,}",
            "今日问答量": qa_count or 0,
            "检索命中率": round(float(avg_confidence) * 100, 1) if avg_confidence is not None else 0.0,
            "问答满意度": satisfaction,
            "平均响应时延": round(float(avg_latency) / 1000, 1) if avg_latency is not None else 0.0,
            "今日模型成本": cost,
        },
        "models": {
            "llm": settings.default_llm_model,
            "embedding": settings.default_embedding_model,
            "rerank": settings.default_rerank_model,
        },
    }
