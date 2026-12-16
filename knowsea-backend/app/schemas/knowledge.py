"""知识库 / 文档 / 切片 / 任务的请求与响应模型。"""

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.schemas.common import ORMModel

KnowledgeBaseName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
KnowledgeBaseVisibility = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class KnowledgeBaseBase(BaseModel):
    name: str
    domain: Optional[str] = None
    description: Optional[str] = None
    visibility: str = "私有"
    embedding_model: Optional[str] = None
    rerank_model: Optional[str] = None
    llm_model: Optional[str] = None
    owner: Optional[str] = None


class KnowledgeBaseCreate(KnowledgeBaseBase):
    name: KnowledgeBaseName
    domain: Optional[str] = Field(default=None, max_length=64)
    visibility: KnowledgeBaseVisibility = "私有"
    id: Optional[str] = Field(default=None, description="不传则自动生成 kb-xxxx")


class KnowledgeBaseUpdate(BaseModel):
    name: KnowledgeBaseName | None = None
    domain: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = None
    status: Optional[str] = None
    visibility: KnowledgeBaseVisibility | None = None
    embedding_model: Optional[str] = None
    rerank_model: Optional[str] = None
    llm_model: Optional[str] = None

    @field_validator("name", "visibility", "status")
    @classmethod
    def reject_explicit_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("不能设为空值；不修改时请省略该字段")
        return value


class KnowledgeBaseOut(ORMModel, KnowledgeBaseBase):
    id: str
    status: str
    created_at: datetime
    updated_at: datetime


class KnowledgeBaseListItem(KnowledgeBaseOut):
    document_count: int | None = None
    published_chunk_count: int | None = None


class DocumentBase(BaseModel):
    title: str
    version: str = "V1.0"
    valid_to: Optional[str] = None
    department: Optional[str] = None
    security_level: str = "内部"
    tags: list[str] = Field(default_factory=list)
    uploader: Optional[str] = None
    source_type: str = "upload"
    source_uri: Optional[str] = None


class DocumentCreate(DocumentBase):
    id: Optional[str] = None
    kb_id: str


class DocumentUpdate(BaseModel):
    title: Optional[str] = None
    version: Optional[str] = None
    valid_to: Optional[str] = None
    status: Optional[str] = None
    tags: Optional[list[str]] = None
    department: Optional[str] = None


class DocumentOut(ORMModel, DocumentBase):
    requires_review: bool = False
    id: str
    kb_id: str
    status: str
    content_hash: Optional[str] = None
    # 历史记录可能为 NULL，容忍后管理页才能列出完整历史
    file_size: Optional[int] = 0
    chunk_count: int = 0
    created_at: datetime
    updated_at: datetime


class RecentUploadOut(BaseModel):
    """最近上传记录：文档 + 最新任务状态，按上传时间倒序。"""

    id: str
    kb_id: str
    kb_name: str
    title: str
    file_size: int = 0
    content_hash: Optional[str] = None
    status: str
    chunk_count: int = 0
    uploader: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    job_id: Optional[str] = None
    job_status: Optional[str] = None
    job_stage: Optional[str] = None
    job_error_code: Optional[str] = None
    job_error_message: Optional[str] = None
    job_attempt: int = 0


class ChunkOut(ORMModel):
    pending_review: bool = False
    id: str
    document_id: str
    kb_id: str
    content: str
    block_order: Optional[int] = None
    block_type: Optional[str] = None
    page_no: Optional[int]
    section_path: Optional[str]
    tags: list
    quality_score: float
    hit_count: int
    vector_status: str
    embedding_model: Optional[str]
    retrieval_note: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    edited_by: Optional[str] = Field(default=None, description="最近一次人工修改人；为空表示仍是解析原文")
    edited_at: Optional[datetime] = None


class ChunkUpdate(BaseModel):
    """人工修改切片正文：保存后重算质量分并重新向量化。"""

    content: str = Field(min_length=1, max_length=8000)

    @field_validator("content")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("切片正文不能为空")
        return value.strip()


class JobStageOut(BaseModel):
    stage: str
    elapsed_ms: int
    detail: Optional[str] = None


class JobLogOut(BaseModel):
    elapsed_ms: int
    stage: str
    level: Literal["INFO", "WARNING", "ERROR"]
    message: str


class JobOut(ORMModel):
    id: str
    document_id: Optional[str]
    source_type: str = "upload"
    stage: str
    status: str
    stage_history: Optional[list[JobStageOut]] = None
    run_logs: Optional[list[JobLogOut]] = None
    attempt: int
    error_code: Optional[str]
    error_message: Optional[str]
    duration_ms: int
    operator: Optional[str]
    created_at: datetime


class DocumentUploadResult(BaseModel):
    """单个文件的上传结果：新建成功或命中 SHA-256 去重。"""

    filename: str
    status: Literal["created", "duplicate", "rejected", "failed"]
    error_code: Optional[str] = None
    document_id: Optional[str] = None
    job_id: Optional[str] = None
    content_hash: Optional[str] = None
    object_uri: Optional[str] = None
    message: Optional[str] = None


class DocumentUploadResponse(BaseModel):
    """批量上传响应，逐文件返回结果，便于前端逐条展示。"""

    total: int
    created: int
    duplicated: int
    rejected: int = 0
    failed: int = 0
    items: list[DocumentUploadResult]
