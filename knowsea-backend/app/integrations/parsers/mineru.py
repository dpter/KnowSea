"""MinerU 解析服务适配器。

对接 MinerU 4.x 批量 API：
  1. POST /file-urls/batch 获取签名上传地址与 batch_id
  2. PUT 签名地址上传原始文件
  3. 轮询 /extract-results/batch/{batch_id} 直到完成或失败
  4. 下载结果 ZIP，提取 Markdown 并转成带章节路径的 ParsedBlock

实现参考 dataset_rag/app/import_process/agent/nodes/node_pdf_to_md.py，
但输出遵循 KnowSea 的 Parser 契约，与数据库和任务表解耦。
"""

from __future__ import annotations

import io
import json
import ipaddress
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import settings
from app.integrations.parsers.stub import markdown_blocks
from app.integrations.parsers.base import ParsedBlock, ParsedDocument, Parser
from app.services.tables import extract_image_refs, normalize_table

# 版面装饰类条目：页眉、页脚、页码、旁注，不含知识内容
_CHROME_TYPES = {
    "page_number", "header", "footer", "page_header", "page_footer",
    "aside_text", "page_footnote",
}


class MinerUParser(Parser):
    def __init__(
        self,
        api_url: str = "http://localhost:8001",
        api_token: str = "",
        poll_interval: int = 3,
        poll_timeout: int = 600,
        request_timeout: int = 60,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.api_token = api_token
        self.poll_interval = max(1, poll_interval)
        self.poll_timeout = max(self.poll_interval, poll_timeout)
        self.request_timeout = request_timeout

    @property
    def name(self) -> str:
        return "MinerUParser"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    @staticmethod
    def _check_business_code(data: dict, action: str) -> None:
        code = data.get("code")
        if code is not None and str(code) != "0":
            raise RuntimeError(f"MinerU {action} 业务错误：code={code}")

    def _request_upload_url(self, client: httpx.Client, filename: str) -> tuple[str, str]:
        resp = client.post(
            "/file-urls/batch",
            headers=self._headers(),
            json={"files": [{"name": filename}], "model_version": "vlm"},
        )
        resp.raise_for_status()
        data = resp.json()
        self._check_business_code(data, "获取上传链接")

        payload = data.get("data") or {}
        urls = payload.get("file_urls") or []
        batch_id = payload.get("batch_id")
        if not urls or not batch_id:
            raise RuntimeError(f"MinerU 获取上传链接失败，返回数据不完整")
        return str(urls[0]), str(batch_id)

    def _blob_url(self, url: str, *, result_download: bool = False) -> None:
        target = urlsplit(url)
        origin = urlsplit(self.api_url)
        allowed = {x.strip().lower() for x in settings.mineru_blob_hosts.split(",") if x.strip()}
        host = target.hostname or ""
        # Permit the configured origin (including loopback in local dev). External storage
        # uses HTTPS and either a configured host or a known public provider suffix.
        if target.username or target.password or not host:
            raise ValueError("MinerU 返回无效的存储地址")
        if (target.scheme, target.netloc) == (origin.scheme, origin.netloc) and target.scheme in {"http", "https"}:
            return
        if target.scheme == "https" and target.port in (None, 443):
            if host in allowed:
                return
            # MinerU Cloud serves result ZIPs from OpenXLab, not its API origin.
            # Only trust this exact host for downloads from the official HTTPS API.
            if (result_download and not allowed and host == "cdn-mineru.openxlab.org.cn"
                and origin.scheme == "https" and origin.hostname == "mineru.net"
                and origin.port in (None, 443) and origin.path.rstrip("/") == "/api/v4"):
                return
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if not allowed and host.endswith((".mineru.net", ".aliyuncs.com", ".amazonaws.com", ".myqcloud.com")):
                    return
        raise ValueError("MinerU 存储地址未在允许范围内；请检查 MINERU_BLOB_HOSTS")

    def _upload_file(self, client: httpx.Client, upload_url: str, file_path: Path) -> None:
        self._blob_url(upload_url)
        size = file_path.stat().st_size
        for mime in (None, "application/pdf"):
            headers = {"Content-Length": str(size)}
            if mime:
                headers["Content-Type"] = mime
            with file_path.open("rb") as source:
                response = client.put(upload_url, content=iter(lambda: source.read(1024 * 1024), b""), headers=headers)
            if response.is_success:
                return
            if response.status_code not in (400, 403):
                break
        raise RuntimeError(f"MinerU 文件上传失败（HTTP {response.status_code}）")

    def _poll_result(self, client: httpx.Client, batch_id: str) -> str:
        deadline = time.monotonic() + self.poll_timeout
        while (remaining := deadline - time.monotonic()) > 0:
            resp = client.get(
                f"/extract-results/batch/{quote(batch_id, safe='')}",
                headers=self._headers(),
                timeout=min(self.request_timeout, remaining),
            )
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                time.sleep(max(0, min(self.poll_interval, deadline - time.monotonic())))
                continue
            resp.raise_for_status()
            data = resp.json()
            self._check_business_code(data, "轮询任务")

            results = ((data.get("data") or {}).get("extract_result")) or []
            for item in results:
                state = str(item.get("state", "")).lower()
                if state == "done":
                    zip_url = item.get("full_zip_url")
                    if not zip_url:
                        raise RuntimeError("MinerU 任务完成但未返回 full_zip_url")
                    return str(zip_url)
                if state in {"failed", "error"}:
                    raise RuntimeError("MinerU 返回解析失败状态")

            time.sleep(max(0, min(self.poll_interval, deadline - time.monotonic())))
        raise TimeoutError("MinerU 解析未在规定时间内完成")

    @staticmethod
    def _structured_blocks(items: list) -> list[ParsedBlock]:
        blocks: list[ParsedBlock] = []
        headings: list[tuple[int, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            level = item.get("text_level")
            text = item.get("text") or ""
            if kind == "text" and type(level) is int and 0 < level <= 6 and isinstance(text, str) and text.strip():
                headings = [(n, title) for n, title in headings if n < level]
                headings.append((level, text.strip()))
                continue
            # 页眉页脚、页码等版面装饰不含知识内容，直接跳过
            if kind in _CHROME_TYPES:
                continue

            image_ref = item.get("img_path")
            image_ref = image_ref if isinstance(image_ref, str) else None
            block_type = "text"
            if kind == "table":
                fields = [item.get("table_caption"), item.get("table_body"), item.get("table_footnote")]
                block_type = "table"
            elif kind == "image":
                fields = [item.get("image_caption"), item.get("image_footnote")]
                if image_ref:
                    fields.insert(0, "![图像](" + image_ref + ")")
                block_type = "image"
            elif kind in ("text", "equation", "code", "list"):
                fields = [text]
            else:
                # 未知类型不能整篇放弃：只要带得出文字就按文本块保留，否则跳过这一条
                fields = [text] if isinstance(text, str) and text.strip() else []

            lines = [part for field in fields for part in (field if isinstance(field, list) else [field])
                     if isinstance(part, str) and part.strip()]
            if not lines:
                continue
            content = "\n\n".join(lines)
            if block_type == "table":
                # MinerU 的表格是 HTML；转成 Markdown 才能保住行列对应关系和表头
                content, _ = normalize_table(content)
            page = item.get("page_idx")
            blocks.append(ParsedBlock(
                content=content,
                page_no=page + 1 if type(page) is int and page >= 0 else None,
                section_path=" / ".join(title for _, title in headings) or None,
                block_type=block_type,
                image_ref=image_ref,
                image_refs=extract_image_refs(content),
            ))
        return blocks

    def _download_result(self, url: str, stem: str) -> ParsedDocument:
        self._blob_url(url, result_download=True)
        max_size = max(1, settings.mineru_result_max_mb) * 1024 * 1024
        buffer = io.BytesIO()
        deadline = time.monotonic() + 120
        with httpx.stream("GET", url, timeout=30, trust_env=False, follow_redirects=False) as response:
            if not response.is_success:
                raise RuntimeError(f"MinerU 结果下载失败（HTTP {response.status_code}）")
            for part in response.iter_bytes(1024 * 1024):
                if time.monotonic() > deadline:
                    raise TimeoutError("MinerU 结果下载超时")
                if buffer.tell() + len(part) > max_size:
                    raise ValueError("MinerU 结果 ZIP 超出大小限制")
                buffer.write(part)
        with zipfile.ZipFile(buffer) as archive:
            entries = archive.infolist()
            if len(entries) > 10000 or sum(item.file_size for item in entries) > max_size * 4:
                raise ValueError("MinerU 结果 ZIP 展开大小或文件数超限")

            def read(entry: zipfile.ZipInfo, limit: int) -> bytes:
                if entry.file_size > limit:
                    raise ValueError("MinerU 结果成员超出大小限制")
                with archive.open(entry) as stream:
                    result = stream.read(limit + 1)
                if len(result) > limit:
                    raise ValueError("MinerU 结果成员超出大小限制")
                return result

            md_entries = [item for item in entries if item.filename.lower().endswith(".md")]
            md = next((item for item in md_entries if PurePosixPath(item.filename).stem == stem), None)
            md = md or next((item for item in md_entries if PurePosixPath(item.filename).name == "full.md"), None)
            md = md or (md_entries[0] if len(md_entries) == 1 else None)
            json_entries = [item for item in entries if item.filename.lower().endswith("content_list.json")]
            source = next((item for item in json_entries if md and
                           PurePosixPath(item.filename).parent == PurePosixPath(md.filename).parent), None)
            source = source or (json_entries[0] if len(json_entries) == 1 else None)
            blocks = []
            if source:
                try:
                    items = json.loads(read(source, max_size))
                except (UnicodeError, json.JSONDecodeError):
                    items = None
                if isinstance(items, list):
                    blocks = self._structured_blocks(items)
            if not blocks and md is not None:
                blocks = markdown_blocks(read(md, max_size).decode("utf-8-sig"))

            # 图片入库与视觉增强是两件事：入库只搬运字节，增强才调用视觉模型
            images: dict[str, bytes] = {}
            if blocks and source and (settings.ingest_image_store or settings.ingest_image_enrichment):
                by_name = {item.filename: item for item in entries}
                base = PurePosixPath(source.filename).parent
                for block in blocks:
                    for ref in block.all_image_refs():
                        if ref in images or len(images) >= settings.ingest_image_max_count:
                            continue
                        path = PurePosixPath(ref)
                        if path.is_absolute() or ".." in path.parts or "\\" in ref:
                            continue
                        item = by_name.get(str(base / path))
                        if (item and item.file_size <= settings.ingest_image_max_bytes
                                and path.suffix.lower() in {".png", ".jpg", ".jpeg"}):
                            images[ref] = read(item, settings.ingest_image_max_bytes)
        return ParsedDocument(blocks=blocks, images=images, parser_name="mineru", parser_version="4.x")

    def parse(
        self, file_path: Path, display_name: str | None = None, *,
        on_progress: Callable[[str], None] | None = None,
    ) -> ParsedDocument:
        def progress(message: str) -> None:
            if on_progress is not None:
                on_progress(message)

        if not file_path.exists():
            raise FileNotFoundError(file_path)

        # trust_env=False：避免系统代理改写签名 URL 的请求头导致 403
        with httpx.Client(
            base_url=self.api_url,
            timeout=self.request_timeout,
            trust_env=False,
        ) as client:
            progress("MinerU：申请 PDF 上传地址")
            upload_url, batch_id = self._request_upload_url(
                client, display_name or file_path.name
            )
            progress("MinerU：正在上传 PDF")
            self._upload_file(client, upload_url, file_path)
            progress("MinerU：PDF 上传完成，等待解析结果")
            zip_url = self._poll_result(client, batch_id)

        progress("MinerU：云端解析完成，正在下载并读取结果")
        return self._download_result(zip_url, Path(display_name or file_path.name).stem)
