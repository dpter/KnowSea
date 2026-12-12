"""检索请求与响应。"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, description="用户问题或检索词")
    knowledge_base_ids: list[str] = Field(default_factory=list, description="不传表示全部知识库")
    top_k: int = Field(default=8, ge=1, le=50)
    threshold: float = Field(default=0.0, ge=0.0, le=1.0)
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    filters: dict[str, Any] = Field(default_factory=dict, description="元数据过滤，练手阶段暂不生效")


class RetrievedChunk(BaseModel):
    chunk_id: str
    document_id: str
    document_title: str
    kb_id: str
    content: str
    score: float
    page_no: int | None = None
    section_path: str | None = None


class SearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    chunks: list[RetrievedChunk]
    took_ms: int
