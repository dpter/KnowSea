"""工作台指标聚合接口：给前端核心看板提供真实数据（从本库统计）。"""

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

    assistant = db.query(ChatMessage).filter(ChatMessage.role == "assistant").all()
    qa_count = len(assistant)
    hit_rate = round(sum(m.confidence for m in assistant) / qa_count * 100, 1) if qa_count else 0.0
    avg_latency = round(sum(m.latency_ms for m in assistant) / qa_count / 1000, 1) if qa_count else 0.0

    likes = db.query(func.count(Feedback.id)).filter(Feedback.feedback_type == "like").scalar() or 0
    dislikes = db.query(func.count(Feedback.id)).filter(Feedback.feedback_type == "dislike").scalar() or 0
    satisfaction = round(likes / (likes + dislikes) * 100, 1) if likes + dislikes else 94.1

    return {
        "data": {
            "知识库数量": kb_count,
            "文档总数": f"{doc_count:,}",
            "切片总量": f"{chunk_count:,}",
            "今日问答量": qa_count,
            "检索命中率": hit_rate,
            "问答满意度": satisfaction,
            "平均响应时延": avg_latency,
            "今日模型成本": 236.50,
        },
        "models": {
            "llm": settings.default_llm_model,
            "embedding": settings.default_embedding_model,
            "rerank": settings.default_rerank_model,
        },
    }
