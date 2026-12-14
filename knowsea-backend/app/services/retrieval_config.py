"""检索档位配置。

行业趋势：不再让用户填切分正则、TopK 数字和相似度阈值，
而是给几个可理解的档位，由系统映射到检索参数，再用评测验证效果。

三档含义：
  fast     快速：少召回、不做重排，适合简单事实题和延迟敏感场景
  standard 标准：混合召回 + 重排，日常默认
  deep     深度：更深召回 + 重排 + 更高门槛，适合复杂问题与研究场景
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import RetrievalConfig

DEPTH_PRESETS: dict[str, dict[str, Any]] = {
    "fast": {
        "label": "快速",
        "description": "少召回、跳过重排，延迟最低；适合简单事实题",
        "top_k": 5,
        "recall_depth": 12,
        "rerank_enabled": False,
        "threshold": 0.0,
    },
    "standard": {
        "label": "标准",
        "description": "混合召回 + 重排，日常问答的默认选择",
        "top_k": 8,
        "recall_depth": 24,
        "rerank_enabled": True,
        "threshold": 0.0,
    },
    "deep": {
        "label": "深度",
        "description": "更深召回 + 重排 + 门槛过滤，适合复杂问题",
        "top_k": 12,
        "recall_depth": 40,
        "rerank_enabled": True,
        "threshold": 0.15,
    },
}

DEFAULT_DEPTH = "standard"


def resolve(kb_id: str, db: Session | None = None) -> dict[str, Any]:
    """解析某知识库实际使用的检索参数：档位默认值 + 库级覆盖。"""
    depth = DEFAULT_DEPTH
    overrides: dict[str, Any] = {}
    if db is not None:
        try:
            row = db.query(RetrievalConfig).filter(RetrievalConfig.kb_id == kb_id).first()
            if row:
                depth = row.depth if row.depth in DEPTH_PRESETS else DEFAULT_DEPTH
                for key in ("top_k", "recall_depth", "threshold"):
                    value = getattr(row, key)
                    if value:
                        overrides[key] = value
                overrides["rerank_enabled"] = bool(row.rerank_enabled)
        except Exception:  # noqa: BLE001 - 配置读取失败不能拖垮检索
            pass

    preset = DEPTH_PRESETS[depth]
    result = {key: preset[key] for key in ("top_k", "recall_depth", "rerank_enabled", "threshold")}
    result.update(overrides)
    result["depth"] = depth
    result["label"] = preset["label"]
    result["description"] = preset["description"]
    return result


def apply_to_search(config: dict[str, Any], request: Any) -> Any:
    """把档位参数写进检索请求。返回新对象，不修改入参。"""
    data = {
        "query": request.query,
        "knowledge_base_ids": request.knowledge_base_ids,
        "mode": request.mode,
        "filters": request.filters,
        "top_k": config["top_k"],
        "threshold": config["threshold"],
        "recall_depth": config["recall_depth"],
        "rerank_enabled": config["rerank_enabled"],
    }
    return request.model_copy(update=data)


def depth_options() -> list[dict[str, Any]]:
    return [{"depth": key, **value} for key, value in DEPTH_PRESETS.items()]
