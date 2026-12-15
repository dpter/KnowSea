"""模型管理接口：提供方、模型实例、场景路由与连通性测试。

所有写操作限管理员；密钥只回 `has_key`，永不返回明文。
每次变更写入 model_change_logs，并让解析缓存立即失效，切换无需重启。
"""

from __future__ import annotations

import math
import time
from typing import Annotated, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_scope, permission
from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.secrets import encrypt
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import ModelChangeLog, ModelInstance, ModelProvider, ModelRoute, ModelTuning
from app.lm import embedding, registry
from app.services import profiles, rerank
from app.db.models import IndexRun, RetrievalProfile
from app.services.model_tuning import embedding_batch, rerank_policy
from app.services.access import require


def model_reader(scope=Depends(current_scope)):
    if 'tiers' in scope.extra:
        require(scope,'models')
    return scope


router = APIRouter(prefix="/models", tags=["models"])

TEST_TIMEOUT = 10  # 连通性测试用短超时，避免拖慢管理页


class ProviderPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(default="remote", pattern="^(remote|local)$")
    base_url: str = Field(min_length=1, max_length=255)
    api_key_env: Optional[str] = Field(default=None, max_length=64)
    api_key: Optional[str] = Field(default=None, max_length=512, description="页面填写时加密入库")
    timeout: int = Field(default=60, ge=1, le=600)
    status: str = Field(default="active", pattern="^(active|disabled)$")
    remark: Optional[str] = Field(default=None, max_length=255)


class ProviderPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    kind: Optional[str] = Field(default=None, pattern="^(remote|local)$")
    base_url: Optional[str] = Field(default=None, max_length=255)
    api_key_env: Optional[str] = Field(default=None, max_length=64)
    api_key: Optional[str] = Field(default=None, max_length=512)
    clear_api_key: bool = False
    timeout: Optional[int] = Field(default=None, ge=1, le=600)
    status: Optional[str] = Field(default=None, pattern="^(active|disabled)$")
    remark: Optional[str] = Field(default=None, max_length=255)


class InstancePayload(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    # 前端把部署方式作为必选项；与服务端校验提供方类型一致，防止选错侧
    kind: Optional[str] = Field(default=None, pattern="^(remote|local)$")
    name: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=128)
    capability: str = Field(default="llm", pattern="^(llm|embedding|rerank)$")
    max_tokens: int = Field(default=1200, ge=1, le=32000)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    extra_params: dict = Field(default_factory=dict, description="附加请求参数，如 chat_template_kwargs")
    status: str = Field(default="active", pattern="^(active|disabled)$")
    remark: Optional[str] = Field(default=None, max_length=255)


class InstancePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    model_id: Optional[str] = Field(default=None, max_length=128)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=32000)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    extra_params: Optional[dict] = None
    status: Optional[str] = Field(default=None, pattern="^(active|disabled)$")
    remark: Optional[str] = Field(default=None, max_length=255)


class RoutePayload(BaseModel):
    scene: str = Field(min_length=1, max_length=32)
    instance_id: Optional[str] = None
    fallback_instance_id: Optional[str] = None


def _log(db: Session, scope: AccessScope, action: str, target: str,
         scene: str | None = None, detail: dict | None = None) -> None:
    db.add(ModelChangeLog(id=new_id("mlog"), scene=scene, action=action, target=target,
                          detail=detail or {}, operator=scope.username))


def _provider_out(provider: ModelProvider) -> dict:
    return {
        "id": provider.id, "name": provider.name, "kind": provider.kind,
        "base_url": provider.base_url, "api_key_env": provider.api_key_env,
        "has_key": bool(provider.api_key_env or provider.api_key_cipher),
        "timeout": provider.timeout, "status": provider.status, "remark": provider.remark,
        "created_at": provider.created_at, "updated_at": provider.updated_at,
    }


def _instance_out(instance: ModelInstance, provider_name: str = "", provider_kind: str = "remote") -> dict:
    return {
        "id": instance.id, "provider_id": instance.provider_id, "provider_name": provider_name,
        "provider_kind": provider_kind,
        "name": instance.name, "model_id": instance.model_id, "capability": instance.capability,
        "max_tokens": instance.max_tokens, "temperature": instance.temperature,
        "extra_params": instance.extra_params or {},
        "status": instance.status, "remark": instance.remark,
        "created_at": instance.created_at, "updated_at": instance.updated_at,
    }


def _route_out(route: ModelRoute, names: dict[str, str]) -> dict:
    resolved = registry.resolve(route.scene, use_cache=False)
    return {
        "scene": route.scene,
        "scene_label": registry.SCENES.get(route.scene, route.scene),
        "instance_id": route.instance_id,
        "instance_name": names.get(route.instance_id or "", ""),
        "fallback_instance_id": route.fallback_instance_id,
        "fallback_name": names.get(route.fallback_instance_id or "", ""),
        "updated_by": route.updated_by, "updated_at": route.updated_at,
        # 页面要显示"当前实际生效的模型"，主用不可用时与配置的主用可能不同
        "effective_model": resolved.model,
        "effective_source": resolved.source,
    }


# ---------- 提供方 ----------

@router.get("/providers", summary="提供方列表")
def list_providers(db: Session = Depends(get_db), scope: AccessScope = Depends(model_reader)):
    rows = db.scalars(select(ModelProvider).order_by(ModelProvider.created_at)).all()
    return [_provider_out(p) for p in rows]


@router.post("/providers", status_code=201, summary="新增提供方")
def create_provider(payload: ProviderPayload, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    provider = ModelProvider(
        id=new_id("mp"), name=payload.name, kind=payload.kind, base_url=payload.base_url.rstrip("/"),
        api_key_env=payload.api_key_env or None,
        api_key_cipher=encrypt(payload.api_key) if payload.api_key else None,
        timeout=payload.timeout, status=payload.status, remark=payload.remark,
    )
    db.add(provider)
    _log(db, scope, "create", "provider", detail={"name": provider.name, "kind": provider.kind})
    db.commit()
    registry.invalidate()
    return _provider_out(provider)


@router.patch("/providers/{provider_id}", summary="修改提供方")
def update_provider(provider_id: str, payload: ProviderPatch, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    provider = db.get(ModelProvider, provider_id)
    if not provider:
        raise NotFoundError("model_provider", provider_id)
    for key, value in payload.model_dump(exclude_unset=True, exclude={"api_key", "clear_api_key"}).items():
        setattr(provider, key, value)
    if payload.clear_api_key:
        provider.api_key_cipher = None
    elif payload.api_key:
        provider.api_key_cipher = encrypt(payload.api_key)
    _log(db, scope, "update", "provider", detail={"id": provider_id})
    db.commit()
    registry.invalidate()
    return _provider_out(provider)


@router.delete("/providers/{provider_id}", summary="删除提供方")
def delete_provider(provider_id: str, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    provider = db.get(ModelProvider, provider_id)
    if not provider:
        raise NotFoundError("model_provider", provider_id)
    if db.scalar(select(ModelInstance).where(ModelInstance.provider_id == provider_id)):
        raise ConflictError("该提供方下仍有模型实例，请先删除实例", code="PROVIDER_IN_USE")
    db.delete(provider)
    _log(db, scope, "delete", "provider", detail={"id": provider_id, "name": provider.name})
    db.commit()
    registry.invalidate()
    return {"deleted": provider_id}


# ---------- 实例 ----------

@router.get("/instances", summary="模型实例列表")
def list_instances(capability: str | None = Query(None), db: Session = Depends(get_db),
                   scope: AccessScope = Depends(model_reader)):
    stmt = select(ModelInstance).order_by(ModelInstance.created_at)
    if capability:
        stmt = stmt.where(ModelInstance.capability == capability)
    rows = db.scalars(stmt).all()
    providers = {p.id: p for p in db.scalars(select(ModelProvider)).all()}
    return [_instance_out(i, providers[i.provider_id].name, providers[i.provider_id].kind)
            if i.provider_id in providers else _instance_out(i) for i in rows]


@router.post("/instances", status_code=201, summary="新增模型实例")
def create_instance(payload: InstancePayload, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    provider = db.get(ModelProvider, payload.provider_id)
    if not provider:
        raise NotFoundError("model_provider", payload.provider_id)
    if payload.kind and provider.kind != payload.kind:
        raise BadRequestError(
            f"部署方式不匹配：该提供方是{('本地推理' if provider.kind == 'local' else '远程 API')}，"
            f"请选择对应类型的提供方", code="PROVIDER_KIND_MISMATCH")
    instance = ModelInstance(id=new_id("mi"),
                             **payload.model_dump(exclude={"kind"}))
    db.add(instance)
    _log(db, scope, "create", "instance",
         detail={"name": instance.name, "model_id": instance.model_id})
    db.commit()
    registry.invalidate()
    return _instance_out(instance, provider.name, provider.kind)


@router.patch("/instances/{instance_id}", summary="修改模型实例")
def update_instance(instance_id: str, payload: InstancePatch, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    instance = db.get(ModelInstance, instance_id)
    if not instance:
        raise NotFoundError("model_instance", instance_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(instance, key, value)
    _log(db, scope, "update", "instance", detail={"id": instance_id})
    db.commit()
    registry.invalidate()
    return _instance_out(instance)


@router.delete("/instances/{instance_id}", summary="删除模型实例")
def delete_instance(instance_id: str, db: Session = Depends(get_db),
                    scope: AccessScope = Depends(permission('models'))):
    instance = db.get(ModelInstance, instance_id)
    if not instance:
        raise NotFoundError("model_instance", instance_id)
    used = db.scalar(select(ModelRoute).where(
        (ModelRoute.instance_id == instance_id) | (ModelRoute.fallback_instance_id == instance_id)))
    if used:
        raise ConflictError(f"场景 {used.scene} 正在使用该实例，请先调整路由", code="INSTANCE_IN_USE")
    db.delete(instance)
    _log(db, scope, "delete", "instance", detail={"id": instance_id, "name": instance.name})
    db.commit()
    registry.invalidate()
    return {"deleted": instance_id}


@router.post("/instances/{instance_id}/test", summary="连通性测试")
def test_instance(instance_id: str, db: Session = Depends(get_db),
                  scope: AccessScope = Depends(permission('models'))):
    """发一句最短的提示验证端点可用；失败时给出原因，不抛异常。"""
    instance = db.get(ModelInstance, instance_id)
    if not instance:
        raise NotFoundError("model_instance", instance_id)
    if instance.capability != "llm":
        raise BadRequestError("目前只支持对大模型实例做连通性测试", code="UNSUPPORTED_CAPABILITY")

    provider = db.get(ModelProvider, instance.provider_id)
    if not provider:
        raise NotFoundError("model_provider", instance.provider_id)

    candidate = registry.ResolvedModel(
        base_url=provider.base_url.rstrip("/"),
        api_key=registry.api_key_for(provider),
        model=instance.model_id,
        timeout=TEST_TIMEOUT,
        temperature=0.0,
        max_tokens=16,
        source="registry",
        instance_id=instance.id,
        instance_name=instance.name,
        provider_name=provider.name,
        # 带上实例的附加参数，否则带思考模式的模型会把 16 个 token 全花在思考上
        extra_params=instance.extra_params or {},
    )
    started = time.perf_counter()
    payload = {"model": candidate.model, "messages": [{"role": "user", "content": "ping"}],
               "max_tokens": 16, "temperature": 0.0,
               **(candidate.extra_params or {})}
    headers = {"Content-Type": "application/json"}
    if candidate.api_key:
        headers["Authorization"] = f"Bearer {candidate.api_key}"
    try:
        # 直接按该实例发请求，绕开场景路由：测的就是实例本身
        with httpx.Client(timeout=TEST_TIMEOUT, trust_env=False) as client:
            response = client.post(candidate.base_url + "/chat/completions",
                                   headers=headers, json=payload)
        elapsed = int((time.perf_counter() - started) * 1000)
        if not response.is_success:
            return {"ok": False, "latency_ms": elapsed,
                    "message": f"HTTP {response.status_code}：{response.text[:120]}"}
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        _log(db, scope, "test", "instance", detail={"id": instance_id, "ok": True})
        db.commit()
        return {"ok": True, "latency_ms": elapsed, "model": candidate.model,
                "message": str(content)[:80]}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        _log(db, scope, "test", "instance", detail={"id": instance_id, "ok": False})
        db.commit()
        return {"ok": False, "latency_ms": elapsed, "message": f"{type(exc).__name__}：{exc}"[:160]}


# ---------- 场景路由 ----------

@router.get("/routes", summary="场景路由")
def list_routes(db: Session = Depends(get_db), scope: AccessScope = Depends(model_reader)):
    routes = {r.scene: r for r in db.scalars(select(ModelRoute)).all()}
    names = {i.id: i.name for i in db.scalars(select(ModelInstance)).all()}
    result = []
    for scene, label in registry.SCENES.items():
        route = routes.get(scene)
        if route:
            result.append(_route_out(route, names))
        else:
            resolved = registry.resolve(scene, use_cache=False)
            result.append({
                "scene": scene, "scene_label": label,
                "instance_id": None, "instance_name": "",
                "fallback_instance_id": None, "fallback_name": "",
                "updated_by": None, "updated_at": None,
                "effective_model": resolved.model, "effective_source": resolved.source,
            })
    return result


@router.put("/routes", summary="设置场景路由")
def set_route(payload: RoutePayload, db: Session = Depends(get_db),
              scope: AccessScope = Depends(permission('models'))):
    if payload.scene not in registry.SCENES:
        raise BadRequestError(f"未知场景：{payload.scene}", code="UNKNOWN_SCENE")
    for instance_id in (payload.instance_id, payload.fallback_instance_id):
        if instance_id and not db.get(ModelInstance, instance_id):
            raise NotFoundError("model_instance", instance_id)
    if payload.instance_id and payload.instance_id == payload.fallback_instance_id:
        raise BadRequestError("主用与降级不能是同一个实例", code="INVALID_ROUTE")

    route = db.scalar(select(ModelRoute).where(ModelRoute.scene == payload.scene))
    before = {"instance_id": route.instance_id if route else None,
              "fallback_instance_id": route.fallback_instance_id if route else None}
    if route is None:
        route = ModelRoute(id=new_id("mroute"), scene=payload.scene)
        db.add(route)
    route.instance_id = payload.instance_id or None
    route.fallback_instance_id = payload.fallback_instance_id or None
    route.updated_by = scope.username
    _log(db, scope, "route", "route", scene=payload.scene,
         detail={"before": before, "after": {"instance_id": route.instance_id,
                                             "fallback_instance_id": route.fallback_instance_id}})
    db.commit()
    registry.invalidate()
    names = {i.id: i.name for i in db.scalars(select(ModelInstance)).all()}
    return _route_out(route, names)


@router.get("/changes", summary="模型变更记录")
def list_changes(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db),
                 scope: AccessScope = Depends(model_reader)):
    rows = db.scalars(select(ModelChangeLog).order_by(ModelChangeLog.created_at.desc()).limit(limit)).all()
    return [{
        "id": r.id, "scene": r.scene, "scene_label": registry.SCENES.get(r.scene or "", ""),
        "action": r.action, "target": r.target, "detail": r.detail,
        "operator": r.operator, "created_at": r.created_at,
    } for r in rows]


RetrievalKind = Literal["embedding", "rerank"]


class TuningPayload(BaseModel):
    batch_size: int = Field(ge=1, le=128, strict=True)
    enabled: bool = True


class InferencePayload(BaseModel):
    profile: str | None = Field(None, min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=512, pattern=r"\S")
    passages: list[Annotated[str, Field(min_length=1, max_length=2000, pattern=r"\S")]] = Field(default_factory=list, max_length=8)


def _runtime(db: Session, kind: RetrievalKind) -> dict:
    row = db.get(ModelTuning, kind)
    profile = profiles.active(db, kind)
    if kind == "embedding":
        state, device = embedding.runtime_status(), settings.bge_device
        enabled, batch_size = True, embedding_batch(db)
    else:
        state, device = rerank.runtime_status(), settings.bge_reranker_device
        enabled, batch_size = rerank_policy(db)
    default = profiles.active(db, kind, 'default')
    options = [dict(id=default.id, name=default.name, dimension=default.dimension)]
    options.extend(dict(id=p.id, name=p.name, dimension=p.dimension) for p in db.scalars(
        select(RetrievalProfile).filter_by(kind=kind).order_by(RetrievalProfile.created_at)))
    if profile.folder and state != 'disabled':
        state = 'configured'
    return {
        "kind": kind, "model": profile.name, "profile": profile.id, "profiles": options,
        "device": device or "cpu", "state": state, "enabled": enabled, "batch_size": batch_size,
        "dimension": profile.dimension,
        "vector_store": settings.vector_store, "hybrid": settings.milvus_hybrid,
        "updated_by": row.updated_by if row else None, "updated_at": row.updated_at if row else None,
    }


@router.get("/runtime/{kind}", summary="当前进程的检索模型加载状态与全局推理策略")
def get_runtime(kind: RetrievalKind, db: Session = Depends(get_db), scope: AccessScope = Depends(permission("models"))):
    return _runtime(db, kind)


@router.put("/runtime/{kind}", summary="调整推理策略，不更换模型权重")
def set_runtime(kind: RetrievalKind, payload: TuningPayload, db: Session = Depends(get_db),
                scope: AccessScope = Depends(permission("models"))):
    if kind == "embedding" and (not payload.enabled or payload.batch_size > 32):
        raise BadRequestError("Embedding 不可停用，文档推理批次限制为 1～32")
    if kind == "rerank" and payload.enabled and not settings.rerank_enabled:
        raise ConflictError("部署配置 RERANK_ENABLED 已关闭，不能在线启用重排")
    db.merge(ModelTuning(kind=kind, updated_by=scope.username or scope.user_id, **payload.model_dump()))
    _log(db, scope, "update", f"runtime:{kind}", detail=payload.model_dump())
    db.commit()
    return _runtime(db, kind)


def _check_embedding(query: str, profile) -> dict:
    vector = profiles.query(profile, query, embedding.generate_query_embedding)
    if not vector:
        return dict(ok=False, message="无法生成查询向量，请检查模型依赖与服务日志")
    dense, sparse = vector["dense"], vector.get("sparse") or {}
    if len(dense) != profile.dimension or not any(dense) or not all(map(math.isfinite, dense)):
        return dict(ok=False, dimension=len(dense), message="向量无效或维度与模型档案不一致，请检查模型和索引")
    if settings.vector_store == "milvus" and settings.milvus_hybrid and (not sparse or not all(map(math.isfinite, sparse.values()))):
        return dict(ok=False, message="混合检索所需的稀疏向量缺失或无效")
    return dict(ok=True, dimension=len(dense), sparse_terms=len(sparse), message="查询向量检测通过，未读写索引")


@router.post("/runtime/{kind}/test", summary="实际运行检索模型，不记录输入文本")
def test_runtime(kind: RetrievalKind, payload: InferencePayload, db: Session = Depends(get_db),
                 scope: AccessScope = Depends(permission("models"))):
    if kind == "rerank":
        if not payload.passages:
            raise BadRequestError("需要 1～8 条候选文本，每条 1～2000 字")
        enabled, batch_size = rerank_policy(db)
        if not enabled:
            raise ConflictError("重排已关闭，请先启用")
    profile = profiles.active(db, kind, payload.profile)
    db.commit()  # 推理期间不占用数据库连接
    start = time.perf_counter()
    try:
        if kind == "embedding":
            result = _check_embedding(payload.query.strip(), profile)
        else:
            scores = rerank.score_passages(payload.query.strip(), payload.passages, batch_size, profile)
            result = dict(ok=bool(scores), scores=scores, message="重排打分完成" if scores else "重排模型未能加载")
    except Exception:
        result = dict(ok=False, message="模型推理失败或输出无效，请检查依赖与服务日志")
    result["latency_ms"] = round((time.perf_counter() - start) * 1000)
    _log(db, scope, "test", f"runtime:{kind}", detail=dict(profile=profile.id, ok=result["ok"], latency_ms=result["latency_ms"]))
    db.commit()
    return result


class ProfilePayload(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r'\S')
    folder: str = Field(pattern=r'^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,119}$')
    dimension: int | None = Field(None, ge=2, le=32768, strict=True)


@router.post('/runtime/{kind}/profiles', status_code=201)
def create_profile(kind: RetrievalKind, body: ProfilePayload, db: Session = Depends(get_db),
                   scope=Depends(permission('models'))):
    if (kind == 'embedding') != (body.dimension is not None):
        raise BadRequestError('仅 Embedding 档案必须填写向量维度')
    profiles.path_for(body.folder)
    profiles.lock_binding(db, kind)
    name = body.name.strip()
    if any(p['name'].casefold() == name.casefold() for p in _runtime(db, kind)['profiles']):
        raise ConflictError('此模型名称已存在')
    item = RetrievalProfile(id=new_id('profile', 16), kind=kind, name=name,
                            dimension=body.dimension, folder=body.folder)
    db.add(item)
    _log(db, scope, 'create', item.id, detail=dict(kind=kind, name=name, dimension=item.dimension))
    db.commit()
    return {'id': item.id}


@router.delete('/runtime/{kind}/profiles/{ident}')
def delete_profile(kind: RetrievalKind, ident: str, db: Session = Depends(get_db), scope=Depends(permission('models'))):
    binding = profiles.lock_binding(db, kind)
    if ident == 'default' or binding.profile == ident or db.scalar(select(IndexRun.id).filter_by(
            status='running', profile=ident).limit(1).with_for_update()):
        raise ConflictError('部署默认、使用中或正在重建的档案不能移除')
    item = db.get(RetrievalProfile, ident, with_for_update=True)
    if not item or item.kind != kind or item.id != ident:
        raise NotFoundError('profile', ident)
    db.delete(item)
    _log(db, scope, 'delete', ident, detail=dict(kind=kind))
    db.commit()
    return {'deleted': ident}


@router.post('/runtime/rerank/profiles/{ident}/activate')
def activate_rerank(ident: str, db: Session = Depends(get_db), scope=Depends(permission('models'))):
    candidate = profiles.active(db, 'rerank', ident)
    enabled, batch_size = rerank_policy(db)
    if not enabled:
        raise ConflictError('请先启用重排')
    db.commit()
    try:
        if not rerank.score_passages('请假', ['休假申请', '费用报销'], batch_size, candidate):
            raise ValueError()
    except Exception as exc:
        raise ConflictError('候选重排模型未通过推理校验，未切换') from exc
    binding = profiles.lock_binding(db, 'rerank')
    profiles.active(db, 'rerank', ident, locked=binding)  # 推理期间可能已移除档案
    _log(db, scope, 'activate', 'runtime:rerank', detail=dict(before=binding.profile, after=ident))
    binding.profile, binding.revision = ident, binding.revision + 1
    db.commit()
    return {'profile': ident}
