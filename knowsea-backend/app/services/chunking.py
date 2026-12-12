"""将解析结果切成检索块，保留原文和类型边界。"""
from dataclasses import replace
import re

from app.core.config import settings
from app.integrations.parsers.base import ParsedBlock


def _text_parts(text: str, limit: int):
    starts = re.compile(r"(?<=[。！？；.!?;])\s*|\n+")
    offset = 0
    while len(text) - offset > limit:
        window = text[offset:offset + limit]
        end = max((m.end() for m in starts.finditer(window) if m.end() >= limit // 2), default=limit)
        yield window[:end].strip()
        offset += end
    if tail := text[offset:].strip():
        yield tail


def _table_parts(text: str, limit: int):
    lines = text.splitlines()
    if len(lines) > 2 and "|" in lines[0] and re.search(r"-{3,}", lines[1]):
        header = "\n".join(lines[:2])
        rows: list[str] = []
        length = len(header)
        for row in lines[2:]:
            if rows and length + 1 + len(row) > limit:
                yield "\n".join([header, *rows])
                rows, length = [], len(header)
            rows.append(row)
            length += 1 + len(row)
        if rows:
            yield "\n".join([header, *rows])
    else:
        # 对结构化 HTML 表格，保留整表而不是截断标签/单元格。
        yield text


def chunk_blocks(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    maximum = max(1, settings.chunk_max_chars)
    result: list[ParsedBlock] = []
    for block in blocks:
        text = block.content.strip()
        if not text:
            continue
        parts = [text] if len(text) <= maximum else (
            _table_parts(text, maximum) if block.block_type == "table" else _text_parts(text, maximum)
        )
        for part in parts:
            if not part:
                continue
            previous = result[-1] if result else None
            if (previous and block.block_type == previous.block_type == "text"
                    and not block.retrieval_note and not previous.retrieval_note
                    and previous.section_path == block.section_path and previous.page_no == block.page_no
                    and len(previous.content) < settings.chunk_min_chars
                    and len(previous.content) + 2 + len(part) <= maximum):
                result[-1] = replace(previous, content=f"{previous.content}\n\n{part}")
            else:
                result.append(replace(block, content=part))
    return result
