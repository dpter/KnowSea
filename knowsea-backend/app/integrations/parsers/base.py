"""文档解析服务统一接口。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedBlock:
    """解析出的内容块，带定位信息（溯源用）。"""
    content: str
    page_no: int | None = None
    section_path: str | None = None
    block_type: str = "text"  # text / table / image


@dataclass
class ParsedDocument:
    blocks: list[ParsedBlock] = field(default_factory=list)
    parser_name: str = ""
    parser_version: str = ""

    @property
    def full_text(self) -> str:
        return "\n\n".join(b.content for b in self.blocks)


class Parser(ABC):
    """所有解析实现的基类。

    解析结果与数据库无关：任何 Parser 都返回 ParsedDocument，
    再由入库管线写入业务库（正文 + 页码 + 章节）。
    """

    @abstractmethod
    def parse(self, file_path: Path) -> ParsedDocument:
        raise NotImplementedError

    @property
    def name(self) -> str:
        return self.__class__.__name__
