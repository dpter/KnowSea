"""文本与 Markdown 本地解析，不推测页码，不读取 Markdown 链接。"""
import re
from pathlib import Path

from app.integrations.parsers.base import ParsedBlock, ParsedDocument, Parser
from app.services.tables import extract_image_refs, normalize_table


_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_HTML_TABLE_START = re.compile(r"<table\b", re.IGNORECASE)


def markdown_blocks(text: str) -> list[ParsedBlock]:
    blocks: list[ParsedBlock] = []
    sections: list[tuple[int, str]] = []
    lines = text.splitlines()
    i = 0
    buffer: list[str] = []
    fence = ""

    def section() -> str | None:
        return " / ".join(title for _, title in sections) or None

    def flush() -> None:
        content = "\n".join(buffer).strip()
        if content:
            blocks.append(ParsedBlock(content=content, section_path=section(),
                                      image_refs=extract_image_refs(content)))
        buffer.clear()

    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if fence:
            buffer.append(raw)
            if line.startswith(fence):
                fence = ""
        elif line.startswith(("```", "~~~")):
            fence = line[:3]
            buffer.append(raw)
        elif match := _HEADING.match(line):
            flush()
            level = len(match[1])
            sections[:] = [(n, title) for n, title in sections if n < level]
            sections.append((level, match[2]))
        elif _HTML_TABLE_START.search(line):
            # MinerU 的 Markdown 用 HTML 表达表格；整段取出后转成 Markdown 表格
            flush()
            start = i
            depth = 0
            while i < len(lines):
                depth += len(re.findall(r"<table\b", lines[i], re.IGNORECASE))
                depth -= len(re.findall(r"</table\s*>", lines[i], re.IGNORECASE))
                i += 1
                if depth <= 0:
                    break
            html = "\n".join(lines[start:i])
            content, _ = normalize_table(html)
            if content.strip():
                blocks.append(ParsedBlock(content=content, section_path=section(), block_type="table",
                                          image_refs=extract_image_refs(html)))
            continue
        elif "|" in line and i + 1 < len(lines) and _TABLE_RULE.match(lines[i + 1]):
            flush()
            start = i
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                i += 1
            content = "\n".join(lines[start:i])
            blocks.append(ParsedBlock(content=content, section_path=section(), block_type="table",
                                      image_refs=extract_image_refs(content)))
            continue
        elif not line:
            flush()
        else:
            buffer.append(raw)
        i += 1
    flush()
    return blocks


class StubParser(Parser):
    """保留已有适配器名称；只接受受管 UTF-8 MD/TXT。"""
    def parse(self, file_path: Path, display_name: str | None = None) -> ParsedDocument:
        text = file_path.read_text(encoding="utf-8-sig")
        if "\x00" in text:
            raise UnicodeError("Unexpected NUL in text")
        if file_path.suffix.lower() == ".md":
            blocks = markdown_blocks(text)
        else:
            blocks = [ParsedBlock(p.strip()) for p in re.split(r"\n\s*\n", text) if p.strip()]
        return ParsedDocument(blocks=blocks, parser_name="local_text", parser_version="1")
