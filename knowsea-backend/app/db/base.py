"""数据库连接、会话、建库与建表工具。

业务库方言由 .env 的 DATABASE_URL 决定，支持 MySQL / PostgreSQL / SQLite。
向量库（Milvus/Qdrant）和解析服务（MinerU）是独立的层，见 integrations/。
"""

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""
    pass


# 通用连接池参数；SQLite 不支持连接池，会被过滤掉
_engine_kwargs: dict = {
    "echo": False,          # 学习时改成 True 可在控制台看到执行的 SQL
    "pool_pre_ping": True,  # 每次取连接先探活，避免拿到失效连接
}
if settings.db_dialect == "sqlite":
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    _engine_kwargs.update(pool_size=10, max_overflow=20, pool_recycle=3600)

engine = create_engine(settings.database_url, **_engine_kwargs)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def ensure_database() -> None:
    """数据库不存在时创建它（仅 MySQL / PostgreSQL；SQLite 会自动建文件）。

    这一步绕开业务 engine 直接连 server，因为目标库此时还不存在。
    """
    dialect = settings.db_dialect
    if dialect == "sqlite":
        return

    url = make_url(settings.database_url)
    if not url.database:
        return

    if dialect == "mysql":
        import pymysql
        server_url = url.set(database=None)
        conn = pymysql.connect(
            host=url.host or "localhost",
            port=int(url.port or 3306),
            user=url.username or "root",
            password=url.password or "",
            charset="utf8mb4",
            autocommit=True,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{url.database}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci"
                )
        finally:
            conn.close()
        return

    if dialect == "postgresql":
        from sqlalchemy import create_engine as ce
        server_engine = ce(url.set(database=None), isolation_level="AUTOCOMMIT")
        try:
            with server_engine.connect() as conn:
                exists = conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": url.database},
                ).scalar()
                if not exists:
                    conn.execute(text(f'CREATE DATABASE "{url.database}"'))
        finally:
            server_engine.dispose()
        return


def get_db():
    """FastAPI 依赖：每个请求一个会话，结束后自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """建库 + 建表（练手阶段用 create_all；正式项目建议用 Alembic 迁移）。"""
    from app.db import models  # noqa: F401  确保模型注册到 Base.metadata
    from app.db.platform import TABLES
    from app.db.platform_schema import platform_enabled, preflight, upgrade_platform
    ensure_database()
    preflight(engine)
    Base.metadata.create_all(bind=engine, tables=[t for t in Base.metadata.sorted_tables if t not in TABLES])
    from app.db.ingest_schema import upgrade_ingest_schema
    upgrade_ingest_schema(engine)
    if platform_enabled():
        upgrade_platform(engine)
