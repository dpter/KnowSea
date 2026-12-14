"""切片质量分：不调模型的规则打分，用于入库时标记需要人工关注的切片。

分数只反映"这一片脱离全文后是否还能独立读懂"，不代表内容对错。
入库时计算，人工编辑后重算；历史切片由启动时的 backfill_quality_scores 补算。
"""
from __future__ import annotations

import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Chunk

logger = logging.getLogger("knowsea.chunk_quality")

# 以这些词开头，说明这片是从句子中间切出来的，脱离上文看不懂
_CONTINUATION_START = re.compile(
    r"^(?:其|该|此|这|那|它|他们|它们|但|并且|而且|然而|因此|所以|同时|此外|另外|以及|或者|"
    r"并|且|而|则|也|又|还|或|和|及|与|即|[a-z]|[，。、；：,;）)】》”’])"
)
_TERMINAL = tuple("。！？；.!?;：:）)】》\"”’|")


def score_chunk(content: str, section_path: str | None = None,
                retrieval_note: str | None = None) -> float:
    """规则打分，返回 0-1：1 表示可独立读懂，越低越需要人工关注。"""
    text = (content or "").strip()
    if not text:
        return 0.0
    score = 1.0
    length = len(text)
    if length < 40:
        score -= 0.45  # 过短，多半是标题、页眉残留或被切碎的半句话
    elif length < 120:
        score -= 0.2
    if length > 3000:
        score -= 0.1  # 过长，检索粒度粗
    if not section_path:
        score -= 0.15  # 没有章节定位，既难判断归属，引用也无法指明位置
    if _CONTINUATION_START.match(text):
        score -= 0.25
    if not text.endswith(_TERMINAL):
        score -= 0.1  # 句子没写完
    if retrieval_note:
        score += 0.05  # 有机器生成的检索辅助说明，略加分
    return round(min(1.0, max(0.0, score)), 2)


def build_search_text(title: str, section_path: str | None,
                      retrieval_note: str | None, body: str) -> str:
    """送去向量化的文本：标题、章节路径、辅助说明和正文拼接。

    切片脱离全文后，章节路径是唯一能说明"这段在讲什么"的上下文，
    所以它必须进检索文本；引用给用户看的仍只是正文。
    """
    return "\n".join(filter(None, (title, section_path, retrieval_note, body)))


def backfill_quality_scores(db: Session, batch_size: int = 500) -> int:
    """补算未评分的历史切片；按 ID 推进，打分后仍为 0 的切片也不会卡住下一批。"""
    updated = 0
    after_id = None
    while True:
        stmt = select(Chunk).where(
            (Chunk.quality_score == 0) | Chunk.quality_score.is_(None),
            Chunk.content.isnot(None), Chunk.content != "",
        )
        if after_id is not None:
            stmt = stmt.where(Chunk.id > after_id)
        chunks = db.scalars(stmt.order_by(Chunk.id).limit(batch_size)).all()
        if not chunks:
            return updated
        after_id = chunks[-1].id
        for chunk in chunks:
            score = score_chunk(chunk.content, chunk.section_path, chunk.retrieval_note)
            if chunk.quality_score != score:
                chunk.quality_score = score
                updated += 1
        db.commit()
