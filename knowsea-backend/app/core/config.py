"""应用配置：全部从环境变量 / .env 读取，代码里不写死密钥。

组件选型通过 .env 切换，各层互不绑定：
  - 业务库：DATABASE_URL（SQLAlchemy 方言，MySQL / PostgreSQL / SQLite）
  - 向量库：VECTOR_STORE（keyword / milvus / qdrant）
  - 解析服务：PARSER_BACKEND（stub / mineru）
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # knowsea-backend/


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "知海 KnowSea API"
    app_env: str = "dev"
    debug: bool = True
    api_prefix: str = "/api/v1"

    # ---- 业务库（事实来源）----
    # MySQL:     mysql+pymysql://user:pass@host:3306/knowsea?charset=utf8mb4
    # PostgreSQL: postgresql+psycopg://user:pass@host:5432/knowsea
    # SQLite:    sqlite:///./data/knowsea.db
    database_url: str = "mysql+pymysql://root:123456@localhost:3306/knowsea?charset=utf8mb4"

    # ---- 向量库（可重建索引，与业务库共存）----
    vector_store: Literal["keyword", "milvus", "qdrant"] = "keyword"
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_collection: str = "knowsea_chunks"
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_collection: str = "knowsea_chunks"

    # ---- 解析服务（独立于数据库）----
    parser_backend: Literal["stub", "mineru"] = "stub"
    mineru_api_url: str = "http://localhost:8001"

    # ---- 检索与模型 ----
    retrieve_mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    min_confidence: float = 0.15

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    default_llm_model: str = "qwen-plus"
    default_embedding_model: str = "bge-m3"
    default_rerank_model: str = "bge-reranker-v2-m3"
    llm_api_key: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def db_dialect(self) -> str:
        """当前业务库方言：mysql / postgresql / sqlite。"""
        return self.database_url.split(":", 1)[0].split("+", 1)[0]


@lru_cache
def get_settings() -> Settings:
    """单例配置，避免每次请求重复解析 .env。"""
    return Settings()


settings = get_settings()
