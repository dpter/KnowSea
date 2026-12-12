"""MinerU 解析服务适配器（骨架）。

MinerU 是独立服务，和数据库无关。接入步骤：
  1. 单独部署 MinerU 4.x API 服务（不要用 latest，锁定版本）
  2. .env 设置 PARSER_BACKEND=mineru 和 MINERU_API_URL
  3. 实现下面的 parse：提交文件 → 轮询任务 → 下载结果 → 转成 ParsedDocument
  4. 保存 MinerU 版本、解析档位、输入文件哈希到 document_versions

返回的 ParsedBlock 带 page_no / section_path，支撑答案溯源到页码章节。
"""

from pathlib import Path
from typing import Any

from app.integrations.parsers.base import ParsedBlock, ParsedDocument, Parser


class MinerUParser(Parser):
    def __init__(self, api_url: str = "http://localhost:8001") -> None:
        self.api_url = api_url.rstrip("/")
        self._client: Any = None

    def _connect(self) -> None:
        if self._client is None:
            try:
                import httpx
            except ImportError as exc:
                raise RuntimeError("使用 MinerU 需要先安装：pip install httpx") from exc
            self._client = httpx.Client(base_url=self.api_url, timeout=60.0)

    def parse(self, file_path: Path) -> ParsedDocument:
        # 真实实现：POST /file_upload → 轮询 /jobs/{id} → GET 结果 → 转 ParsedBlock
        self._connect()
        raise NotImplementedError(
            "MinerU 解析待实现：需按锁定的 MinerU 4.x 版本契约对接输出格式"
        )
