"""统一挂载 API v1 路由。

注意：各子路由已自带自己的前缀，这里只负责聚合，不要重复加 prefix。
"""

from fastapi import APIRouter

from app.api import auth, chat, evaluation, knowledge, models, retrieval, workbench

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(models.router)
api_router.include_router(workbench.router)
api_router.include_router(knowledge.chunk_router)
api_router.include_router(knowledge.job_list_router)
api_router.include_router(knowledge.kb_router)
api_router.include_router(knowledge.doc_router)
api_router.include_router(knowledge.job_router)
api_router.include_router(retrieval.router)
api_router.include_router(chat.router)
api_router.include_router(evaluation.router)
