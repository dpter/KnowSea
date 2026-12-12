"""知识库 / 文档 / 切片 / 任务的请求与响应模型。"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class KnowledgeBaseBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    domain: Optional[str] = None
    description: Optional[str] = None
    visibility: str = "全公司"
    embedding_model: Optional[str] = None
    rerank_model: Optional[str] = None
    llm_model: Optional[str] = None
    owner: Optional[str] = None


class KnowledgeBaseCreate(KnowledgeBaseBase):
    id: Optional[str] = Field(default=None, description="不传则自动生成 kb-xxxx")


class KnowledgeBaseUpdate(BaseModel):
    name: Optional[str] = None
    domain: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    visibility: Optional[str] = None
    embedding_model: Optional[str] = None
    rerank_model: Optional[str] = None
    llm_model: Optional[str] = None


class KnowledgeBaseOut(ORMModel, KnowledgeBaseBase):
    id: str
    status: str
    created_at: datetime
    updated_at: datetime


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
    id: str
    kb_id: str
    status: str
    content_hash: Optional[str]
    chunk_count: int
    created_at: datetime
    updated_at: datetime


class ChunkOut(ORMModel):
    id: str
    document_id: str
    kb_id: str
    content: str
    page_no: Optional[int]
    section_path: Optional[str]
    tags: list
    quality_score: float
    hit_count: int
    vector_status: str
    embedding_model: Optional[str]


class JobOut(ORMModel):
    id: str
    document_id: Optional[str]
    stage: str
    status: str
    attempt: int
    error_code: Optional[str]
    error_message: Optional[str]
    duration_ms: int
    operator: Optional[str]
    created_at: datetime
