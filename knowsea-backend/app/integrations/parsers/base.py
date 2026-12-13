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
    image_ref: str | None = None
    retrieval_note: str | None = None
    # 一个块里可能有多张图（表格单元格、图注），解析器统一收集
    image_refs: list[str] = field(default_factory=list)

    def all_image_refs(self) -> list[str]:
        refs = list(self.image_refs)
        if self.image_ref and self.image_ref not in refs:
            refs.insert(0, self.image_ref)
        return refs


@dataclass
class ParsedDocument:
    blocks: list[ParsedBlock] = field(default_factory=list)
    images: dict[str, bytes] = field(default_factory=dict)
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
    def parse(self, file_path: Path, display_name: str | None = None) -> ParsedDocument:
        """display_name 用于对外服务保留原始文件名（本地路径可能已重命名）。"""
        raise NotImplementedError

    @property
    def name(self) -> str:
        return self.__class__.__name__
