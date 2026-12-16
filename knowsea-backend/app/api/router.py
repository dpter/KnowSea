"""统一挂载 API v1 路由。

注意：各子路由已自带自己的前缀，这里只负责聚合，不要重复加 prefix。
"""

from fastapi import APIRouter

from app.api import (
    access,
    auth,
    billing,
    chat,
    connectors,
    evaluation,
    feedback,
    knowledge,
    models,
    monitoring,
    platform,
    retrieval,
    vectors,
    workbench,
)

api_router = APIRouter()
api_router.include_router(platform.router)
api_router.include_router(auth.router)
api_router.include_router(billing.router)
api_router.include_router(vectors.router)
api_router.include_router(access.router)
api_router.include_router(models.router)
api_router.include_router(monitoring.router)
api_router.include_router(workbench.router)
api_router.include_router(knowledge.chunk_router)
api_router.include_router(knowledge.job_list_router)
api_router.include_router(knowledge.kb_router)
api_router.include_router(knowledge.doc_router)
api_router.include_router(knowledge.job_router)
api_router.include_router(retrieval.router)
api_router.include_router(chat.router)
# /chat/feedback/stats 与 /chat/feedback/{id} 的静态路径先于 chat 中同前缀的列表接口注册
api_router.include_router(feedback.router)
api_router.include_router(evaluation.router)
api_router.include_router(connectors.router)
