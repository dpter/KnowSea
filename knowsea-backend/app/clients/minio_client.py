"""MinIO 对象存储客户端（沿用 dataset_rag 的配置与使用方式）。"""

from __future__ import annotations

import logging
from pathlib import Path

from minio import Minio

from app.core.config import settings

logger = logging.getLogger("knowsea.minio")


def get_minio_client() -> Minio | None:
    """未配置 endpoint 时返回 None，便于本地无 MinIO 环境直接跳过。"""
    if not settings.minio_endpoint:
        return None
    return Minio(
        endpoint=settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )


def upload_file_to_minio(
    local_path: Path,
    object_name: str,
    content_type: str = "application/octet-stream",
) -> str:
    """把本地文件塞进 MinIO，返回 `bucket/object_name`。"""
    client = get_minio_client()
    if client is None:
        raise RuntimeError("MinIO 未配置：请检查 MINIO_ENDPOINT")

    bucket = settings.minio_bucket_name or "knowledge-base-files"
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
        logger.info("MinIO 桶已创建：%s", bucket)

    client.fput_object(
        bucket_name=bucket,
        object_name=object_name,
        file_path=str(local_path),
        content_type=content_type,
    )
    logger.info("文件已写入 MinIO：%s/%s", bucket, object_name)
    return f"{bucket}/{object_name}"
