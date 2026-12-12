"""练手版解析器：从文本文件读取内容，按空行切块，带模拟页码。

零外部依赖，用来跑通「上传 → 解析 → 切分 → 入库」链路。
"""

from pathlib import Path

from app.integrations.parsers.base import ParsedBlock, ParsedDocument, Parser


class StubParser(Parser):
    def parse(self, file_path: Path) -> ParsedDocument:
        if not file_path.exists():
            raise FileNotFoundError(file_path)

        text = file_path.read_text(encoding="utf-8", errors="ignore")
        blocks = [
            ParsedBlock(content=part.strip(), page_no=i // 3 + 1, block_type="text")
            for i, part in enumerate(text.split("\n\n"))
            if part.strip()
        ]
        return ParsedDocument(
            blocks=blocks,
            parser_name="stub",
            parser_version="0.1",
        )
