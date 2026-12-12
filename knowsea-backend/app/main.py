"""知海 KnowSea API 入口。

启动：
    uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
文档：
    http://localhost:8000/docs
"""

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.health import router as health_router
from app.api.router import api_router
from app.core.config import settings
from app.core.errors import (
    APIError, api_error_handler, unhandled_error_handler, validation_error_handler,
)
from app.core.utils import new_id
from app.db.base import SessionLocal, init_db
from app.db.seed import seed_all


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用启动时建表并灌入演示数据；正式项目这里换成 Alembic 迁移。"""
    init_db()
    with SessionLocal() as db:
        seed_all(db)
    yield


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description="企业级 RAG 知识库平台 · 练手版 API 骨架",
    lifespan=lifespan,
    debug=settings.debug,
)

# 跨域：让前端 5173 端口能直接调用
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


logger = logging.getLogger("knowsea")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """请求 ID + 访问日志：ID 贯穿日志与错误响应，便于排障。"""
    request.state.request_id = new_id("req", 10)
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        "%s %s -> %s (%dms) [request_id=%s]",
        request.method, request.url.path, response.status_code,
        elapsed_ms, request.state.request_id,
    )
    response.headers["X-Request-ID"] = request.state.request_id
    return response


# 统一错误响应
app.add_exception_handler(APIError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(Exception, unhandled_error_handler)

# 健康检查不放版本前缀，方便容器 / 网关探活
app.include_router(health_router)

# 业务路由统一带 /api/v1
app.include_router(api_router, prefix=settings.api_prefix)


@app.get("/", tags=["meta"], summary="服务信息")
def root() -> dict:
    return {
        "name": settings.app_name,
        "version": __version__,
        "docs": "/docs",
        "health": ["/health/live", "/health/ready"],
        "api_prefix": settings.api_prefix,
        "components": {
            "database": settings.db_dialect,
            "vector_store": settings.vector_store,
            "parser": settings.parser_backend,
        },
    }
