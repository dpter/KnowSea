"""工作台指标聚合接口：给前端核心看板提供真实数据（从本库统计）。"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import permission
from app.core.auth import AccessScope
from app.core.config import settings
from app.db.base import get_db
from app.db.models import ChatMessage, Chunk, Document, Feedback, KnowledgeBase
from app.db.publication import published_chunk
from app.services.billing import usage_query, totals
from app.services.access import can
from app.services.profiles import active

router = APIRouter(prefix="/workbench", tags=["workbench"])


@router.get("/overview", summary="核心看板指标")
def overview(
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('overview')),
) -> dict:
    kb_count = db.scalar(func.count(KnowledgeBase.id)) or 0
    doc_count = db.scalar(select(func.count(Document.id)).where(Document.status != "deleted")) or 0
    chunk_count = db.scalar(select(func.count(Chunk.id)).select_from(Chunk).join(Document).where(published_chunk())) or 0

    # 数据库时间是无时区 UTC；按 UTC+8 的自然日取半开区间，卡片和趋势共用一次聚合。
    today = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=8))).replace(
        hour=0, minute=0, second=0, microsecond=0)
    start = today.astimezone(timezone.utc).replace(tzinfo=None) - timedelta(days=6)
    boundaries = [start + timedelta(days=i) for i in range(8)]
    stamp = ChatMessage.created_at
    is_today = stamp >= boundaries[-2]
    counts = [func.count(case(((stamp >= left) & (stamp < right), 1)))
              for left, right in zip(boundaries, boundaries[1:])]
    *daily_counts, avg_confidence, avg_latency = db.execute(
        select(*counts, func.avg(case((is_today, ChatMessage.confidence))),
               func.avg(case((is_today, ChatMessage.latency_ms))))
        .where(ChatMessage.role == "assistant", stamp >= start, stamp < boundaries[-1])
    ).one()
    daily_qa = [{"date": (today.date() - timedelta(days=6 - i)).isoformat(), "count": count}
                for i, count in enumerate(daily_counts)]

    likes, dislikes = db.execute(select(
        func.count(case((Feedback.feedback_type == "like", 1))),
        func.count(case(((Feedback.feedback_type == "dislike") & or_(Feedback.issue_type.is_(None), Feedback.issue_type != "转人工"), 1))),
    )).one()
    # 没有反馈就如实回 null，不能填一个 94.1 冒充真实满意度
    satisfaction = round(likes / (likes + dislikes) * 100, 1) if likes + dislikes else None
    cost = None
    if can(scope, 'billing'):
        charges = totals(db.execute(usage_query(boundaries[-2], boundaries[-1])).one())
        if not charges['unpriced']:
            cost = charges['cost']

    return {
        "data": {
            "知识库数量": kb_count,
            "文档总数": f"{doc_count:,}",
            "切片总量": f"{chunk_count:,}",
            "今日问答量": daily_counts[-1],
            "平均置信度": round(float(avg_confidence) * 100, 1) if avg_confidence is not None else None,
            "问答满意度": satisfaction,
            "平均响应时延": round(float(avg_latency) / 1000, 1) if avg_latency is not None else None,
            "今日模型成本": cost,
        },
        "daily_qa": daily_qa,
        "models": {
            "llm": settings.default_llm_model,
            "embedding": active(db).name,
            "rerank": active(db, "rerank").name,
        },
    }
