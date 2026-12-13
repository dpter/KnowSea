"""Contextual Retrieval：入库前为每个切片补一段"它在全文中的位置"说明。

问题：切片脱离上下文后，代词、相对指代和省略主语会让它无法被正确检索。
例如"涉密项目除外"单独拿出来，既不知道在说什么，也不知道适用范围。

做法（Anthropic 方案）：把整篇文档的摘要和切片一起交给小模型，
让它生成 50-100 token 的情境说明，拼在切片前再建索引。
实测 top-20 检索失败率下降约 35%，叠加混合检索与重排后约 67%。

成本控制：
  - 默认关闭（CONTEXT_ENRICHMENT_ENABLED=false），因为每个切片都要一次模型调用
  - 文档全文只截取前若干字符作为定位依据，避免长文档反复传全文
  - 失败时只记警告并跳过该切片，不阻断入库
"""

from __future__ import annotations

import logging

from app.core.config import settings
from app.core.logging_utils import safe_str
from app.integrations.parsers.base import ParsedBlock
from app.lm.llm import LLMError, complete, llm_available

logger = logging.getLogger("knowsea.context")

# 传给模型的文档定位摘要长度上限，控制单次调用的 token 成本
EXCERPT_CHARS = 4000

SYSTEM_PROMPT = """你在为检索系统给文档切片补充情境说明。

任务：用一两句话说明这个切片在整个文档中的位置和作用，让它脱离原文也能被正确检索。
只输出情境说明本身，不要复述切片内容，不要加任何前缀或解释。

要求：
- 点明所属章节、讨论的主题、适用的对象或范围
- 保留切片里出现的编号、型号、条款号等精确信息
- 控制在 80 字以内"""


def _excerpt(blocks: list[ParsedBlock]) -> str:
    text = "\n".join(block.content for block in blocks)
    return text[:EXCERPT_CHARS]


def build_context_notes(
    document_title: str,
    blocks: list[ParsedBlock],
    excerpt: str | None = None,
) -> list[str | None]:
    """为每个切片生成情境说明；不可用或失败时对应位置为 None。"""
    if not settings.context_enrichment_enabled or not llm_available():
        return [None] * len(blocks)

    document_excerpt = excerpt if excerpt is not None else _excerpt(blocks)
    notes: list[str | None] = []
    for block in blocks:
        user = (
            f"<document>\n标题：{document_title}\n{document_excerpt}\n</document>\n\n"
            f"<chunk>\n章节：{block.section_path or '未标注'}\n{block.content}\n</chunk>"
        )
        try:
            note = complete(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": user}],
                model=settings.context_enrichment_model or settings.llm_default_model,
                temperature=0.0,
                max_tokens=settings.context_enrichment_max_tokens,
            )
            notes.append(note.strip()[:400] or None)
        except LLMError as exc:
            logger.warning("切片情境说明生成失败：%s", safe_str(exc))
            notes.append(None)
    return notes
