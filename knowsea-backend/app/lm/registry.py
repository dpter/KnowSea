"""模型注册表解析：按场景决定用哪个模型实例。

配置来源有两层：
  1. 数据库注册表（模型管理页写入）：provider + instance + 场景路由
  2. 环境变量（.env）：注册表查不到时回落，保证数据库为空时行为不变

切换免重启：解析结果缓存 30 秒，写操作调用 invalidate() 立即失效。
密钥按 provider 的 api_key_env 优先，其次解密 api_key_cipher，本地端点允许无密钥。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secrets import decrypt
from app.db.base import SessionLocal
from app.db.models import ModelInstance, ModelProvider, ModelRoute

logger = logging.getLogger("knowsea.registry")

# 场景标识 → 显示名；新增场景时在这里登记
SCENES: dict[str, str] = {
    "chat": "问答生成",
    "query_understanding": "查询理解",
    "context_enrichment": "情境增强",
    "judge": "评测裁判",
}

@dataclass
class ResolvedModel:
    """一次调用实际使用的模型配置。"""

    base_url: str
    api_key: str
    model: str
    timeout: int
    temperature: float
    max_tokens: int
    source: str  # registry / settings
    instance_id: str = ""
    instance_name: str = ""
    provider_name: str = ""
    extra_params: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return bool(self.base_url and self.model)


_cache: dict[str, tuple[float, "ResolvedModel | None"]] = {}
_chain_cache: dict[str, tuple[float, list["ResolvedModel"]]] = {}
_TTL = 30.0


def invalidate() -> None:
    """配置变更后清空缓存，使切换立即生效。"""
    _cache.clear()
    _chain_cache.clear()


def _settings_model_for(scene: str) -> ResolvedModel:
    """注册表没有配置时，按环境变量给出该场景的模型。"""
    if scene == "chat":
        model = settings.default_llm_model
    elif scene == "query_understanding":
        model = settings.query_understanding_model or settings.llm_default_model
    elif scene == "context_enrichment":
        model = settings.context_enrichment_model or settings.llm_default_model
    else:
        model = settings.llm_default_model
    return ResolvedModel(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=model,
        timeout=settings.llm_timeout,
        temperature=settings.llm_default_temperature,
        max_tokens=settings.llm_max_tokens,
        source="settings",
        instance_name=model,
        provider_name="环境变量",
    )


def api_key_for(provider: ModelProvider) -> str:
    """按提供方配置取密钥：环境变量优先，其次 settings 同名配置，最后解密入库密文。

    .env 由 pydantic-settings 读入 settings，未必写进 os.environ，
    所以两边都要查，否则注册表里的实例会拿不到密钥而全部 401。
    """
    env_name = provider.api_key_env
    if env_name:
        value = os.environ.get(env_name, "") or str(getattr(settings, env_name.lower(), "") or "")
        if value:
            return value
        logger.warning("提供方 %s 配置的密钥环境变量 %s 未设置", provider.name, env_name)
    if provider.api_key_cipher:
        return decrypt(provider.api_key_cipher) or ""
    return ""


def _from_instance(db: Session, instance_id: str) -> ResolvedModel | None:
    instance = db.get(ModelInstance, instance_id)
    if instance is None or instance.status != "active":
        return None
    provider = db.get(ModelProvider, instance.provider_id)
    if provider is None or provider.status != "active":
        return None
    return ResolvedModel(
        base_url=provider.base_url.rstrip("/"),
        api_key=api_key_for(provider),
        model=instance.model_id,
        timeout=provider.timeout,
        temperature=instance.temperature,
        max_tokens=instance.max_tokens,
        extra_params=instance.extra_params or {},
        source="registry",
        instance_id=instance.id,
        instance_name=instance.name,
        provider_name=provider.name,
    )


def _load(scene: str) -> ResolvedModel | None:
    with SessionLocal() as db:
        route = db.query(ModelRoute).filter(ModelRoute.scene == scene).first()
        if route is None:
            return None
        primary = _from_instance(db, route.instance_id) if route.instance_id else None
        if primary and primary.usable:
            return primary
        # 主用不可用时用降级实例；降级也没有就回落环境变量
        if route.fallback_instance_id:
            fallback = _from_instance(db, route.fallback_instance_id)
            if fallback and fallback.usable:
                logger.warning("场景 %s 的主用模型不可用，已降级到 %s", scene, fallback.instance_name)
                return fallback
    return None


def resolve(scene: str, use_cache: bool = True) -> ResolvedModel:
    """解析场景对应的模型；注册表没有可用配置时回落到环境变量。"""
    if scene not in SCENES:
        scene = "chat"
    now = time.monotonic()
    if use_cache:
        cached = _cache.get(scene)
        if cached and cached[0] > now:
            return cached[1] or _settings_model_for(scene)

    resolved: ResolvedModel | None
    try:
        resolved = _load(scene)
    except Exception as exc:  # noqa: BLE001 - 注册表不可用不能拖垮问答
        logger.warning("读取模型注册表失败，回落环境变量：%s", type(exc).__name__)
        resolved = None

    _cache[scene] = (now + _TTL, resolved)
    return resolved or _settings_model_for(scene)


def resolve_chain(scene: str) -> list[ResolvedModel]:
    """返回该场景的调用链：主用在前，降级在后，用于失败重试。

    必须缓存：每次大模型调用都会走到这里，不缓存则每次都要新开库会话查路由表，
    并对主用与降级两个 provider 各做一次 PBKDF2 密钥派生。一次问答要调
    查询理解、生成、可能还有裁判，等于把这份开销乘上好几倍。
    """
    now = time.monotonic()
    cached = _chain_cache.get(scene)
    if cached and cached[0] > now:
        return list(cached[1])
    chain = _build_chain(scene)
    _chain_cache[scene] = (now + _TTL, chain)
    return list(chain)


def _build_chain(scene: str) -> list[ResolvedModel]:
    chain: list[ResolvedModel] = []
    try:
        with SessionLocal() as db:
            route = db.query(ModelRoute).filter(ModelRoute.scene == scene).first()
            if route:
                for instance_id in (route.instance_id, route.fallback_instance_id):
                    if not instance_id:
                        continue
                    item = _from_instance(db, instance_id)
                    if item and item.usable and all(item.model != c.model for c in chain):
                        chain.append(item)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取模型调用链失败：%s", type(exc).__name__)

    primary = resolve(scene)
    if primary.usable and all(primary.model != c.model or primary.base_url != c.base_url for c in chain):
        chain.append(primary)
    # 环境变量配置永远作为兜底，避免注册表配错时整条链路不可用
    safety = _settings_model_for(scene)
    if safety.usable and all(safety.model != c.model or safety.base_url != c.base_url for c in chain):
        chain.append(safety)
    return chain


def scene_options() -> list[dict[str, Any]]:
    return [{"scene": key, "label": label} for key, label in SCENES.items()]
