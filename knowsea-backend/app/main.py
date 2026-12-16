"""知海 KnowSea API 入口。

启动：
    uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
文档：
    http://localhost:8000/docs
"""

import logging
import threading
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.health import router as health_router
from app.api.router import api_router
from app.api.platform_open import router as open_router
from app.core.config import settings
from app.core.errors import (
    APIError,
    api_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.core.logging_utils import (
    bind_log_context,
    configure_logging,
    reset_log_context,
)
from app.core.timeutils import UTCJSONResponse
from app.core.utils import new_id
from app.db.base import SessionLocal, init_db
from app.db.models import DirectoryNode, User
from app.db.seed import seed_all, seed_models, seed_users
from app.services.access import bootstrap

configure_logging()


def initialize_directory(db):
    """只在全新环境初始化账号，已有业务库绝不补建默认口令的演示用户。"""
    development = settings.app_env.lower() in {"dev", "development", "local", "test"}
    if not development and (not settings.auth_enabled or not settings.auth_token_secret.strip()):
        raise RuntimeError("非开发环境必须启用 AUTH_ENABLED 并配置固定的 AUTH_TOKEN_SECRET")
    if not db.get(DirectoryNode, "root") and db.query(User.id).first() is None:
        password = settings.bootstrap_admin_password
        if development and not password:
            seed_all(db)
            seed_users(db)
        else:
            from app.api.auth import ensure_user

            secret = password.get_secret_value() if password else ""
            if not 12 <= len(secret.strip()) <= 128 or len(secret) > 128:
                raise RuntimeError("空库首次启动必须提供 12～128 位 BOOTSTRAP_ADMIN_PASSWORD")
            ensure_user(db, "admin", secret, display_name="超级管理员", role="admin")
            db.flush()
    bootstrap(db)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """建表、迁移账号范围，再启动任务恢复和后台工作线程。"""
    from app.services.monitoring import ensure_rules, run_monitor
    from app.services.profiles import ensure_bindings

    init_db()
    with SessionLocal() as db:
        initialize_directory(db)
        seed_models(db)
        ensure_rules(db)
        ensure_bindings(db)
        db.commit()
    # 补算历史切片质量分、恢复上次被中断的入库任务；任何失败都不影响启动
    from app.services.job_resume import recovery_loop, startup_maintenance

    maintenance = startup_maintenance()
    if any(maintenance.values()):
        logger.info("启动维护完成：%s", maintenance)
    # 预热向量与重排模型：首问从 11s 降到 300ms 以内
    if settings.vector_store == 'milvus' or settings.rerank_enabled:
        threading.Thread(target=_warmup_models, name="model-warmup", daemon=True).start()
    from app.services.evaluation_jobs import run_worker
    from app.services.sync_scheduler import run_scheduler

    stop_workers = threading.Event()
    workers = [
        threading.Thread(target=target, args=(stop_workers,), name=name, daemon=True)
        for name, target in (("alert-monitor", run_monitor), ("connector-scheduler", run_scheduler),
                             ("job-recovery", recovery_loop), ("evaluation-worker", run_worker))
    ]
    for worker in workers:
        worker.start()
    try:
        yield
    finally:
        stop_workers.set()
        for worker in workers:
            worker.join(timeout=1)


def _warmup_models() -> None:
    """后台预热模型，失败只记日志，不影响服务启动。"""
    try:
        from app.lm.embedding import generate_embeddings
        from app.services.rerank import get_reranker_model

        from app.services import profiles
        from app.db.base import SessionLocal
        with SessionLocal() as db:
            emb, rank = profiles.active(db), profiles.active(db, "rerank")
        profiles.docs(emb, ["预热"], generate_embeddings)
        if rank.folder:
            profiles.load(rank)
        else:
            get_reranker_model()
        logger.info("模型预热完成")
    except Exception as exc:  # noqa: BLE001 - 预热失败不能拖垮启动
        logger.warning("模型预热失败：%s", exc)


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description="KnowSea 企业级 AI 知识底座",
    lifespan=lifespan,
    debug=settings.debug,
    # 统一给响应中的 UTC 时间加时区标记，避免前端按本地时间误读
    default_response_class=UTCJSONResponse,
)

# 跨域：让前端 5173 端口能直接调用
app.add_middleware(
    CORSMiddleware,
    # 配空时回落到显式本地来源，绝不退化成 "*"：通配符加 allow_credentials 会被浏览器拒绝，
    # 且等于对任意站点开放带凭证的跨域调用
    allow_origins=settings.cors_origin_list or ["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


logger = logging.getLogger("knowsea")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """请求 ID + 访问日志：ID 贯穿日志与错误响应，便于排障。"""
    request.state.request_id = new_id("req", 10)
    tokens = bind_log_context(request_id=request.state.request_id)
    started = time.perf_counter()
    response = None
    try:
        response = await call_next(request)
        return response
    finally:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        status_code = response.status_code if response is not None else 500
        logger.info(
            "%s %s -> %s (%dms) [request_id=%s]",
            request.method, ("/open/v1/evidence/{ref}" if request.url.path.startswith("/open/v1/evidence/")
                             else request.url.path), status_code,
            elapsed_ms, request.state.request_id,
        )
        if response is not None:
            response.headers["X-Request-ID"] = request.state.request_id
        reset_log_context(tokens)


# 统一错误响应
app.add_exception_handler(APIError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(Exception, unhandled_error_handler)

# 健康检查不放版本前缀，方便容器 / 网关探活
app.include_router(health_router)
app.include_router(open_router)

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
