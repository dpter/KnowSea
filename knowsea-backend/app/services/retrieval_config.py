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

from sqlalchemy import select
from sqlalchemy.orm import Session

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
SEARCH_FIELDS = ("top_k", "recall_depth", "rerank_enabled", "threshold")


def merge_config(depth: str | None, overrides: dict[str, Any]) -> dict[str, Any]:
    """只对条数沿用旧协议的 0 = 档位默认；阈值 0 和重排 False 均是有效覆盖。"""
    if depth not in DEPTH_PRESETS:
        depth = DEFAULT_DEPTH
    config = {"depth": depth, **DEPTH_PRESETS[depth]}
    for key in SEARCH_FIELDS:
        value = overrides.get(key)
        if value is None or (key in ("top_k", "recall_depth") and value == 0):
            continue
        config[key] = value
    return config


def from_row(row: RetrievalConfig | None) -> dict[str, Any]:
    if row is None:
        return merge_config(DEFAULT_DEPTH, {})
    # 旧页面只提交档位时，接口固定写入 (0, 0, True, 0)。新记录总是写入正的条数。
    if row.top_k == row.recall_depth == 0 and row.rerank_enabled and row.threshold == 0:
        return merge_config(row.depth, {})
    return merge_config(row.depth, {key: getattr(row, key) for key in SEARCH_FIELDS})


def resolve(kb_id: str | None, db: Session | None = None, *, depth: str | None = None,
            overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """当前档位沿用库级配置；试用其他档位从预设开始。显式请求参数优先。"""
    row = None
    if db is not None and kb_id:
        row = db.scalar(select(RetrievalConfig).where(RetrievalConfig.kb_id == kb_id))
    saved = from_row(row)
    if depth and depth != saved["depth"]:
        return merge_config(depth, overrides or {})
    if not overrides:
        return saved
    return merge_config(saved["depth"], {**saved, **overrides})


def apply_to_search(config: dict[str, Any], request: Any) -> Any:
    """把档位参数写进检索请求。返回新对象，不修改入参。"""
    return request.model_copy(update={key: config[key] for key in SEARCH_FIELDS})


def depth_options() -> list[dict[str, Any]]:
    return [{"depth": key, **value} for key, value in DEPTH_PRESETS.items()]
