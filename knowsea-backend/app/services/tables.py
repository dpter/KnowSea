"""HTML 表格与图片引用的清洗工具。

MinerU 的解析结果里，表格以 HTML 形式出现（`<table><tr><td>…`），
直接入库会带来三个问题：
  1. 标签噪声进入向量文本和大模型上下文，降低检索与生成质量
  2. 前端展示成原始标签
  3. 表格被按句号切分，出现 `。</td></tr><tr>` 这类半截标签

这里把 HTML 表格转成 Markdown 表格：保留表头与行列对应关系，
超长时由 chunking 按行切分并重复表头。rowspan/colspan 做近似展开，
保证列对齐；图片引用转成 Markdown 语法，便于统一收集与展示。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

_IMG_SRC = re.compile(r"<img[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\u00a0]+")


def extract_image_refs(text: str) -> list[str]:
    """收集文本里的图片引用（HTML `<img src>` 与 Markdown `![]()`），保持出现顺序去重。"""
    if not text:
        return []
    refs: list[str] = []
    for pattern in (_IMG_SRC, _MD_IMAGE):
        for match in pattern.finditer(text):
            ref = match.group(1).strip()
            if ref and ref not in refs:
                refs.append(ref)
    return refs


def strip_image_refs(text: str) -> str:
    """去掉正文里的图片引用标记。

    图片通过切片字段单独暴露，正文里留着 `![](images/<哈希>.jpg)` 只会污染
    向量文本、大模型上下文和引用展示。
    """
    if not text:
        return ""
    text = _IMG_SRC.sub(" ", text)
    text = _MD_IMAGE.sub(" ", text)
    lines = [_WS.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def html_to_text(html: str) -> str:
    """把 HTML 片段压成纯文本：去掉标签、`<br>` 转换行、合并空白。"""
    if not html:
        return ""
    text = re.sub(r"(?i)<br\s*/?>", "\n", html)
    text = _TAG.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    lines = [_WS.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


class _TableCollector(HTMLParser):
    """收集表格行列；嵌套表格只取最外层。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int, int]]] = []
        self._depth = 0
        self._row: list[tuple[str, int, int]] | None = None
        self._cell: list[str] | None = None
        self._span: tuple[int, int] = (1, 1)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.rows = []
            return
        if self._depth != 1:
            return
        attributes = {k.lower(): (v or "") for k, v in attrs}
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
            try:
                rowspan = max(1, int(attributes.get("rowspan") or 1))
            except ValueError:
                rowspan = 1
            try:
                colspan = max(1, int(attributes.get("colspan") or 1))
            except ValueError:
                colspan = 1
            self._span = (min(rowspan, 200), min(colspan, 50))
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")
        elif tag == "img" and self._cell is not None:
            src = attributes.get("src", "").strip()
            if src:
                self._cell.append(f"![]({src})")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "table":
            if self._depth == 1:
                self._depth = 0
            else:
                self._depth = max(0, self._depth - 1)
            return
        if self._depth != 1:
            return
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = _WS.sub(" ", "".join(self._cell)).strip()
            self._row.append((text, self._span[0], self._span[1]))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._cell is not None:
            self._cell.append(data)


def _expand_grid(rows: list[list[tuple[str, int, int]]]) -> list[list[str]]:
    """把 rowspan / colspan 近似展开成规整网格，保证列对齐。"""
    grid: list[list[str | None]] = []
    for index, row in enumerate(rows):
        while len(grid) <= index:
            grid.append([])
        line = grid[index]
        column = 0
        for text, rowspan, colspan in row:
            while column < len(line) and line[column] is not None:
                column += 1
            # 跨行跨列：只在起始格放内容，其余留空，避免同一句话被重复成多列
            for r in range(rowspan):
                target = index + r
                while len(grid) <= target:
                    grid.append([])
                cells = grid[target]
                while len(cells) < column + colspan:
                    cells.append(None)
                for c in range(colspan):
                    if cells[column + c] is None:
                        cells[column + c] = text if (r == 0 and c == 0) else ""
            column += colspan
    width = max((len(line) for line in grid), default=0)
    return [[(cell or "") for cell in line] + [""] * (width - len(line)) for line in grid]


def _escape(cell: str) -> str:
    return cell.replace("|", "\\|").replace("\n", " ").strip()


def html_table_to_markdown(html: str) -> str | None:
    """HTML 表格 → Markdown 表格；解析不出行列时返回 None。"""
    if not html or "<table" not in html.lower():
        return None
    collector = _TableCollector()
    try:
        collector.feed(html)
        collector.close()
    except Exception:
        return None
    if not collector.rows:
        return None
    grid = _expand_grid(collector.rows)
    if not grid or not grid[0]:
        return None

    lines = ["| " + " | ".join(_escape(cell) for cell in grid[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in grid[0]) + " |")
    for row in grid[1:]:
        lines.append("| " + " | ".join(_escape(cell) for cell in row) + " |")
    return "\n".join(lines)


def normalize_table(html: str) -> tuple[str, bool]:
    """返回 (可入库的表格文本, 是否成功转成 Markdown)。

    转不成 Markdown 时退回纯文本，至少不让标签噪声进入向量与上下文。
    """
    markdown = html_table_to_markdown(html)
    if markdown:
        return markdown, True
    return html_to_text(html), False
