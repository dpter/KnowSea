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
    # dataset_rag 使用 MINERU_BASE_URL；两者同时存在时优先用 mineru_base_url
    mineru_base_url: str = ""
    mineru_api_token: str = ""
    mineru_poll_interval: int = 3
    mineru_poll_timeout: int = 600
    mineru_model_source: str = "modelscope"

    # ---- 上传文件 ----
    upload_dir: str = "data/uploads"
    max_upload_mb: int = 200
    allowed_upload_exts: str = ".pdf,.md,.txt"
    max_upload_files: int = 12
    max_upload_batch_mb: int = 400
    mineru_result_max_mb: int = 64
    mineru_blob_hosts: str = ""  # 可选：签名存储主机列表；API 主机始终允许
    ingest_image_enrichment: bool = False

    # ---- 日志 ----
    log_level: str = "INFO"
    log_dir: str = "logs"
    log_retention_days: int = 7
    log_console_enable: bool = True
    log_console_level: str = "INFO"
    log_file_enable: bool = True
    log_file_level: str = "INFO"
    log_file_retention: str = "7 days"

    # ---- 检索与模型 ----
    retrieve_mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    min_confidence: float = 0.15

    # P1 切分 / 融合 / 重排参数
    chunk_max_chars: int = 800
    chunk_min_chars: int = 200
    rrf_k: int = 60
    rerank_max_topk: int = 10
    rerank_min_topk: int = 1
    rerank_gap_ratio: float = 0.25
    rerank_gap_abs: float = 0.5

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    default_llm_model: str = "qwen-plus"
    default_embedding_model: str = "bge-m3"
    default_rerank_model: str = "bge-reranker-v2-m3"
    llm_api_key: str = ""

    # ---- 以下字段来自 dataset_rag 的 .env，为后续 P1/P2 移植预留 ----
    # 模型下载与缓存
    modelscope_offline: bool = False
    modelscope_cache: str = ""
    hf_home: str = ""
    md_root_dir: str = "temp-files/"

    # LLM Provider（百炼兼容模式）
    llm_default_model: str = "qwen-flash"
    vl_model: str = "qwen3-vl-plus"
    openai_api_key: str = ""
    openai_base_url: str = ""
    llm_default_temperature: float = 0.1

    # BGE-M3 Embedding
    bge_m3_path: str = ""
    bge_m3: str = "BAAI--bge-m3"
    bge_device: str = "cpu"
    bge_fp16: bool = False
    item_name_diag: bool = False
    # 复用 dataset_rag 环境生成 Embedding（避免重复安装 torch 等重依赖）
    embedding_sidecar_python: str = ""
    embedding_sidecar_root: str = ""

    # Milvus 扩展配置
    milvus_url: str = ""
    chunks_collection: str = "kb_chunks"
    entity_name_collection: str = "kb_graph_entity_names"
    item_name_collection: str = "kb_item_names"
    embedding_dim: int = 1024
    milvus_metric_type: str = "COSINE"
    milvus_min_cosine_score: float = 0.75
    milvus_timeout: int = 60

    # Neo4j（可选）
    neo4j_uri: str = ""
    neo4j_database: str = "neo4j"
    neo4j_username: str = ""
    neo4j_password: str = ""

    # MongoDB 历史（可选）
    mongo_url: str = ""
    mongo_db_name: str = ""

    # MinIO 对象存储（可选）
    minio_endpoint: str = ""
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket_name: str = ""
    minio_pdf_dir: str = "pdf_files"
    minio_img_dir: str = "/upload-images"
    minio_secure: bool = False

    # Reranker
    bge_reranker_large: str = ""
    bge_reranker_device: str = "cpu"
    bge_reranker_fp16: bool = False

    # 联网搜索 MCP
    mcp_dashscope_base_url: str = ""

    @property
    def mineru_effective_base_url(self) -> str:
        """优先使用 dataset_rag 风格配置，兼容 KnowSea 原有字段。"""
        return self.mineru_base_url or self.mineru_api_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def db_dialect(self) -> str:
        """当前业务库方言：mysql / postgresql / sqlite。"""
        return self.database_url.split(":", 1)[0].split("+", 1)[0]

    @property
    def upload_dir_path(self) -> Path:
        """上传目录绝对路径；相对路径按项目根解析。"""
        path = Path(self.upload_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def log_dir_path(self) -> Path:
        """日志目录绝对路径。"""
        path = Path(self.log_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def allowed_upload_ext_set(self) -> set[str]:
        """允许上传的扩展名集合（小写，含点）。"""
        return {x.strip().lower() for x in self.allowed_upload_exts.split(",") if x.strip()}


@lru_cache
def get_settings() -> Settings:
    """单例配置，避免每次请求重复解析 .env。"""
    return Settings()


settings = get_settings()
