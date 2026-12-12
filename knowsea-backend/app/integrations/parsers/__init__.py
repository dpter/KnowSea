"""文档解析服务适配器（MinerU 等）。"""

from app.integrations.parsers.base import ParsedDocument, Parser
from app.integrations.parsers.mineru import MinerUParser
from app.integrations.parsers.stub import StubParser


def get_parser() -> Parser:
    """按配置返回解析器实例。"""
    from app.core.config import settings

    if settings.parser_backend == "mineru":
        return MinerUParser(api_url=settings.mineru_api_url)
    return StubParser()


__all__ = ["Parser", "ParsedDocument", "StubParser", "MinerUParser", "get_parser"]
