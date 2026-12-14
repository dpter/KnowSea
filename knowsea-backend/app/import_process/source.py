"""受管原件的存储、校验和恢复。"""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO

from app.clients.minio_client import get_minio_client
from app.core.config import BASE_DIR, settings
from app.core.errors import BadRequestError
from app.db.models import Document

from app.integrations.parsers.office import OFFICE_SUFFIXES

# 受管原件支持的格式：Office 文件在本地解析，不依赖 MinerU
FORMATS = {".pdf", ".md", ".txt"} | OFFICE_SUFFIXES
BUFFER_SIZE = 1024 * 1024


def supported_suffixes() -> set[str]:
    formats = FORMATS & settings.allowed_upload_ext_set
    return formats if settings.parser_backend == "mineru" else formats - {".pdf"}


def stage_upload(source: BinaryIO, filename: str, doc_id: str, limit: int) -> tuple[Path, str, int]:
    suffix = Path(filename).suffix.lower()
    if suffix not in supported_suffixes():
        raise BadRequestError("文件格式未启用；当前支持：" + ", ".join(sorted(supported_suffixes())),
                              code="FILE_TYPE_NOT_ALLOWED")
    directory = settings.upload_dir_path / datetime.now().strftime("%Y%m%d")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{doc_id}{suffix}"
    digest = hashlib.sha256()
    count = 0
    temp = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as stream:
            temp = Path(stream.name)
            while part := source.read(min(BUFFER_SIZE, max(1, limit - count + 1))):
                if count == 0 and suffix == ".pdf" and not part.startswith(b"%PDF-"):
                    raise BadRequestError("文件内容不是 PDF", code="INVALID_PDF")
                count += len(part)
                if count > limit:
                    raise BadRequestError("文件超出大小限制", code="FILE_TOO_LARGE")
                digest.update(part)
                stream.write(part)
        if count == 0:
            raise BadRequestError("文件为空", code="EMPTY_FILE")
        temp.replace(target)
        return target, digest.hexdigest(), count
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def managed_path(doc: Document) -> Path:
    if (doc.source_type not in ("upload", "connector") or not doc.content_hash or not doc.source_uri):
        raise BadRequestError("文档没有受管上传原件", code="UNMANAGED_SOURCE")
    path = Path(doc.source_uri)
    resolved = (path if path.is_absolute() else BASE_DIR / path).resolve()
    root = settings.upload_dir_path.resolve()
    if (not resolved.is_relative_to(root) or resolved.parent.parent != root
            or not resolved.parent.name.isascii() or not resolved.parent.name.isdigit()
            or len(resolved.parent.name) != 8 or resolved.stem != doc.id
            or resolved.suffix not in FORMATS):
        raise BadRequestError("文档来源不在受管上传目录", code="UNMANAGED_SOURCE")
    return resolved


def _check_integrity(path: Path, expected: str) -> None:
    if not path.is_file() or path.stat().st_size > settings.max_upload_mb * BUFFER_SIZE:
        raise BadRequestError("受管原件不存在或超出大小限制", code="INVALID_SOURCE")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != expected:
        raise BadRequestError("原件哈希校验失败", code="INVALID_SOURCE")


def restore_source(doc: Document) -> Path:
    target = managed_path(doc)
    if not target.exists() and doc.object_uri:
        client = get_minio_client()
        if client is not None:
            bucket, key = doc.object_uri.split("/", 1)
            target.parent.mkdir(parents=True, exist_ok=True)
            response = client.get_object(bucket, key)
            temp = None
            try:
                with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                    temp = Path(stream.name)
                    size = 0
                    for part in response.stream(BUFFER_SIZE):
                        size += len(part)
                        if size > settings.max_upload_mb * BUFFER_SIZE:
                            raise BadRequestError("恢复原件超出大小限制", code="INVALID_SOURCE")
                        stream.write(part)
                _check_integrity(temp, doc.content_hash)
                temp.replace(target)
            finally:
                response.close()
                response.release_conn()
                if temp is not None:
                    temp.unlink(missing_ok=True)
    _check_integrity(target, doc.content_hash)
    return target
