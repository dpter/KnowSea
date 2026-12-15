"""BGE-M3 稠密 + 稀疏双向量适配器（dataset_rag 路线，可降级）。

优先顺序：
  1. KnowSea venv 自带 pymilvus.model（本地模型）
  2. 配置 EMBEDDING_SIDECAR_* 时，调用 dataset_rag 的 venv 执行 sidecar
  3. 都不可用时返回 None，由调用方降级到关键词检索
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging_utils import safe_str

logger = logging.getLogger("knowsea.embedding")

_model: Any = None
_model_tried = False
_model_lock = threading.Lock()


class SidecarEmbedding:
    """通过 dataset_rag 的 Python 环境生成 Embedding，避免重复安装重依赖。"""

    def __init__(self, python: str, root: str) -> None:
        self.python = Path(python)
        self.root = Path(root)
        self.script = Path(__file__).resolve().parents[2] / "scripts" / "embed_sidecar.py"

    def _call(self, texts: list[str], mode: str) -> dict[str, Any]:
        payload = json.dumps({"texts": texts, "mode": mode}, ensure_ascii=False)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(self.root) + os.pathsep + env.get("PYTHONPATH", "")
        try:
            completed = subprocess.run(
                [str(self.python), str(self.script)],
                input=payload,
                text=True,
                capture_output=True,
                timeout=300,
                cwd=str(self.root),
                env=env,
            )
        except Exception as exc:
            raise RuntimeError(f"Embedding sidecar 调用失败：{safe_str(exc)}") from exc
        if completed.returncode != 0:
            raise RuntimeError(
                f"Embedding sidecar 退出码 {completed.returncode}：{completed.stderr[-500:]}"
            )
        return json.loads(completed.stdout.strip().splitlines()[-1])

    def encode_documents(self, texts: list[str]) -> dict[str, Any]:
        return self._call(texts, "doc")

    def encode_queries(self, texts: list[str]) -> dict[str, Any]:
        return self._call(texts, "query")


def runtime_status() -> str:
    if not _model_tried:
        return "unloaded"
    if isinstance(_model, SidecarEmbedding):
        return "sidecar"
    return "loaded" if _model is not None else "unavailable"


def get_bge_m3_ef() -> Any | None:
    """获取 BGE-M3 单例；不可用时返回 None。"""
    global _model, _model_tried
    if _model_tried:
        return _model
    with _model_lock:
        # 双检，且必须"先加载、后置位"：并发入库线程若读到 tried=True 而 model 仍是 None，
        # 会静默拿不到向量，最终报一个误导性的 EMBEDDING_INCOMPLETE；
        # 没有锁时还可能同时载入两份 BGE-M3（每份约 2GB 内存）
        if _model_tried:
            return _model
        _model = _load_bge_m3()
        _model_tried = True
    return _model


def _load_bge_m3(local_path: str | None = None) -> Any | None:
    try:
        from pymilvus.model.hybrid import BGEM3EmbeddingFunction
    except ImportError:
        BGEM3EmbeddingFunction = None  # type: ignore[assignment]

    model_name = local_path or settings.bge_m3_path or settings.bge_m3 or "BAAI/bge-m3"

    if BGEM3EmbeddingFunction is not None:
        device = settings.bge_device or "cpu"

        def _init(target_device: str) -> Any:
            return BGEM3EmbeddingFunction(
                model_name=model_name,
                device=target_device,
                use_fp16=settings.bge_fp16 if target_device.startswith("cuda") else False,
                normalize_embeddings=True,
            )

        try:
            model = _init(device)
            logger.info("BGE-M3 模型初始化成功：%s（%s）", model_name, device)
            return model
        except Exception as exc:
            if device.startswith("cuda"):
                logger.warning("BGE-M3 在 %s 初始化失败，改试 CPU：%s", device, safe_str(exc))
                try:
                    model = _init("cpu")
                    logger.info("BGE-M3 模型初始化成功：%s（cpu）", model_name)
                    return model
                except Exception as cpu_exc:
                    logger.warning("BGE-M3 CPU 初始化也失败：%s", safe_str(cpu_exc))
            else:
                logger.warning("BGE-M3 本地初始化失败：%s", safe_str(exc))

    if local_path:
        return None  # 指定档案绝不能回退到另一套权重

    # 本地 pymilvus.model 不可用 → 走 dataset_rag venv sidecar
    if settings.embedding_sidecar_python and settings.embedding_sidecar_root:
        if not Path(settings.embedding_sidecar_python).exists():
            logger.warning(
                "Embedding sidecar Python 不存在：%s", settings.embedding_sidecar_python
            )
        else:
            logger.info(
                "Embedding 使用 dataset_rag sidecar：%s", settings.embedding_sidecar_python
            )
            return SidecarEmbedding(
                settings.embedding_sidecar_python,
                settings.embedding_sidecar_root,
            )

    logger.info("BGE-M3 不可用，向量化已跳过")
    return None


def _sparse_to_dicts(sparse: Any, count: int) -> list[dict[int, float]]:
    result: list[dict[int, float]] = []
    indptr = sparse.indptr
    for i in range(count):
        indices = sparse.indices[indptr[i]:indptr[i + 1]].tolist()
        values = sparse.data[indptr[i]:indptr[i + 1]].tolist()
        result.append({int(k): float(v) for k, v in zip(indices, values)})
    return result


def _normalize_embeddings(embeddings: dict[str, Any], count: int) -> dict[str, Any] | None:
    sparse = embeddings.get("sparse")
    if sparse is None:
        sparse_dicts = [{} for _ in range(count)]
    elif isinstance(sparse, list):
        # sidecar 已经转成 {int: float} dict，JSON key 是字符串，这里转回 int
        sparse_dicts = [
            {int(k): float(v) for k, v in item.items()}
            for item in sparse
        ]
    else:
        sparse_dicts = _sparse_to_dicts(sparse, count)
    return {
        "dense": [list(map(float, item)) for item in embeddings["dense"]],
        "sparse": sparse_dicts,
    }


def generate_embeddings(texts: list[str]) -> dict[str, Any] | None:
    """批量生成文档向量，返回 dense 列表 + sparse 字典列表。"""
    if not texts:
        return None
    model = get_bge_m3_ef()
    if model is None:
        return None
    try:
        return _normalize_embeddings(model.encode_documents(texts), len(texts))
    except Exception as exc:
        logger.warning("BGE-M3 文档向量生成失败：%s", safe_str(exc))
        return None


def generate_query_embedding(text: str) -> dict[str, Any] | None:
    """生成查询向量，供后续 Milvus 检索使用。"""
    model = get_bge_m3_ef()
    if model is None or not text:
        return None
    try:
        result = _normalize_embeddings(model.encode_queries([text]), 1)
        if not result:
            return None
        return {"dense": result["dense"][0], "sparse": result["sparse"][0]}
    except Exception as exc:
        logger.warning("BGE-M3 查询向量生成失败：%s", safe_str(exc))
        return None
