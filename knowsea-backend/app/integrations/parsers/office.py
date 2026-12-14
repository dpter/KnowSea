"""Word / Excel / PPT 本地解析：不调用外部服务，保留章节结构和表格。

- docx：按正文顺序取段落和表格；标题样式（Heading 1-6 / 标题 N）构成章节路径。
- xlsx：每个工作表一个表格块，首个非空行作为表头，章节路径为工作表名。
- pptx：每页一个文本块（标题 + 正文），页码为幻灯片序号；页内表格单独成块。

页眉页脚、批注、演讲者备注不进入检索内容。
"""
from __future__ import annotations

import re
from pathlib import Path

from app.integrations.parsers.base import ParsedBlock, ParsedDocument, Parser

OFFICE_SUFFIXES = {".docx", ".xlsx", ".pptx"}
_HEADING = re.compile(r"^(?:Heading|标题)\s*(\d)$", re.IGNORECASE)
# 单个工作表最多读取的行数、单个单元格保留的字符数，防止异常大的表格拖垮入库
MAX_SHEET_ROWS = 5000
MAX_CELL_CHARS = 500


def rows_to_markdown(header: list[str], rows: list[list[str]]) -> str | None:
    """把二维表转成 Markdown 表格；没有表头或没有任何数据行时返回 None。"""

    def cell(value: str) -> str:
        return " ".join(str(value or "").split())[:MAX_CELL_CHARS].replace("|", "\\|")

    head = [cell(value) for value in header]
    if not any(head) or not any(any(str(v or "").strip() for v in row) for row in rows):
        return None
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines.extend("| " + " | ".join(cell(v) for v in row) + " |" for row in rows)
    return "\n".join(lines)


def _table_block(table: any, section: str | None, page_no: int | None) -> ParsedBlock | None:
    grid = [[cell.text if cell is not None else "" for cell in row.cells] for row in table.rows]
    if len(grid) < 2:
        return None
    content = rows_to_markdown(grid[0], grid[1:])
    return ParsedBlock(content=content, section_path=section, page_no=page_no,
                       block_type="table") if content else None


def parse_docx(path: Path) -> ParsedDocument:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(path))
    blocks: list[ParsedBlock] = []
    sections: list[tuple[int, str]] = []

    for element in document.element.body.iterchildren():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            block = _table_block(Table(element, document), " / ".join(t for _, t in sections) or None, None)
            if block:
                blocks.append(block)
            continue
        if tag != "p":
            continue
        paragraph = Paragraph(element, document)
        text = paragraph.text.strip()
        style = getattr(getattr(paragraph, "style", None), "name", "") or ""
        if match := _HEADING.match(style.strip()):
            level = int(match.group(1))
            sections[:] = [(n, title) for n, title in sections if n < level]
            if text:
                sections.append((level, text[:120]))
            continue
        if text:
            blocks.append(ParsedBlock(content=text, section_path=" / ".join(t for _, t in sections) or None))
    return ParsedDocument(blocks=blocks, parser_name="python-docx")


def parse_xlsx(path: Path) -> ParsedDocument:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    blocks: list[ParsedBlock] = []
    try:
        for sheet in workbook.worksheets:
            grid: list[list[str]] = []
            for row in sheet.iter_rows(max_row=MAX_SHEET_ROWS, values_only=True):
                values = ["" if value is None else str(value).strip() for value in row]
                if any(values):
                    grid.append(values)
                if len(grid) >= MAX_SHEET_ROWS:
                    break
            if len(grid) < 2:
                continue
            content = rows_to_markdown(grid[0], grid[1:])
            if content:
                blocks.append(ParsedBlock(content=content, section_path=f"工作表 {sheet.title}"[:255],
                                          block_type="table"))
    finally:
        workbook.close()
    return ParsedDocument(blocks=blocks, parser_name="openpyxl")


def parse_pptx(path: Path) -> ParsedDocument:
    from pptx import Presentation

    presentation = Presentation(str(path))
    blocks: list[ParsedBlock] = []
    for number, slide in enumerate(presentation.slides, start=1):
        section = f"第 {number} 页"
        lines: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_table", False):
                block = _table_block(shape.table, section, number)
                if block:
                    blocks.append(block)
                continue
            if not getattr(shape, "has_text_frame", False):
                continue
            text = shape.text_frame.text.strip()
            if text:
                # 标题放在最前面，正文按原有段落换行
                lines.insert(0, text) if shape == slide.shapes.title else lines.append(text)
        if lines:
            blocks.append(ParsedBlock(content="\n".join(lines), section_path=section, page_no=number))
    return ParsedDocument(blocks=blocks, parser_name="python-pptx")


_PARSERS = {".docx": parse_docx, ".xlsx": parse_xlsx, ".pptx": parse_pptx}


class OfficeParser(Parser):
    """按扩展名在本地解析 Office 文件；文件损坏时统一抛 ValueError。"""

    def parse(self, file_path: Path, display_name: str | None = None) -> ParsedDocument:
        parser = _PARSERS.get(file_path.suffix.lower())
        if parser is None:
            raise ValueError("不支持的 Office 格式")
        try:
            return parser(file_path)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"文件无法解析，可能已损坏或不是有效的 {file_path.suffix} 文件") from exc

    @property
    def name(self) -> str:
        return "OfficeParser"
