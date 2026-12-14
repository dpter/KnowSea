"""纯检索接口：只召回切片，不调用大模型。"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_scope
from app.core.auth import AccessScope
from app.core.errors import NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import KnowledgeBase, RetrievalConfig
from app.schemas.retrieval import SearchRequest, SearchResponse
from app.services import retrieval_config
from app.services.access import event, limited, require
from app.services.retrieval import retriever

router = APIRouter(prefix="/retrieval", tags=["retrieval"])


@router.post("/search", response_model=SearchResponse, summary="混合检索调试")
def search(
    payload: SearchRequest,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(current_scope),
):
    # 权限范围由认证态决定，检索阶段即生效
    result = retriever.search(db, payload, access=limited(scope))
    event(db,scope.user_id,'retrieval.search','search',documents=sorted({c.document_id for c in result.chunks}))
    db.commit()
    return result


# ---------- 检索策略配置 ----------

class RetrievalConfigPayload(BaseModel):
    kb_id: str = Field(min_length=1)
    depth: str = Field(default="standard", pattern="^(fast|standard|deep)$")
    top_k: int | None = Field(default=None, ge=0, le=50)
    recall_depth: int | None = Field(default=None, ge=0, le=200)
    rerank_enabled: bool | None = None
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class PreviewPayload(BaseModel):
    kb_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    depth: str | None = Field(default=None, pattern="^(fast|standard|deep)$")


def _config_item(kb: KnowledgeBase, row: RetrievalConfig | None) -> dict:
    return {"kb_id": kb.id, "kb_name": kb.name, "configured": row is not None,
            **retrieval_config.from_row(row)}


@router.get("/config", summary="检索策略列表")
def list_configs(db: Session = Depends(get_db), scope: AccessScope = Depends(current_scope)):
    scope = limited(scope, 'manage')
    query = db.query(KnowledgeBase, RetrievalConfig).outerjoin(
        RetrievalConfig, RetrievalConfig.kb_id == KnowledgeBase.id)
    if scope.kb_ids is not None and not scope.is_admin:
        query = query.filter(KnowledgeBase.id.in_(scope.kb_ids))
    return [_config_item(kb, row) for kb, row in query]


@router.get("/config/options", summary="检索档位说明")
def config_options(scope: AccessScope = Depends(current_scope)):
    return retrieval_config.depth_options()


@router.put("/config", summary="保存检索策略")
def save_config(payload: RetrievalConfigPayload, db: Session = Depends(get_db),
                scope: AccessScope = Depends(current_scope)):
    require(scope,'manage',payload.kb_id)
    kb = db.get(KnowledgeBase, payload.kb_id)
    if kb is None:
        raise NotFoundError("knowledge_base", payload.kb_id)
    row = db.query(RetrievalConfig).filter(RetrievalConfig.kb_id == payload.kb_id).first()
    if row is None:
        row = RetrievalConfig(id=new_id("rcfg"), kb_id=payload.kb_id)
        db.add(row)
    config = retrieval_config.merge_config(payload.depth, payload.model_dump())
    for key in ("depth", *retrieval_config.SEARCH_FIELDS):
        setattr(row, key, config[key])
    row.updated_by = scope.username
    db.commit()
    return _config_item(kb, row)


@router.post("/config/preview", response_model=SearchResponse, summary="按当前策略试搜")
def preview(payload: PreviewPayload, db: Session = Depends(get_db),
            scope: AccessScope = Depends(current_scope)):
    """用指定档位跑一次真实检索，让人检查切块与命中轨迹。不落库、不调大模型。"""
    require(scope,'manage',payload.kb_id)
    require(scope,'read',payload.kb_id)
    config = retrieval_config.resolve(payload.kb_id, db, depth=payload.depth)
    request = retrieval_config.apply_to_search(config, SearchRequest(
        query=payload.query, knowledge_base_ids=[payload.kb_id]))
    return retriever.search(db, request, access=scope)
