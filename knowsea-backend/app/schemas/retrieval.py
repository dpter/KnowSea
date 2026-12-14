"""检索请求与响应。"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, description="用户问题或检索词")
    knowledge_base_ids: list[str] = Field(default_factory=list, description="不传表示全部知识库")
    top_k: int = Field(default=8, ge=1, le=50)
    threshold: float = Field(default=0.0, ge=0.0, le=1.0, description="仅作用于稠密语义分，稀疏分不适用")
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    filters: dict[str, Any] = Field(default_factory=dict, description="元数据过滤条件")
    recall_depth: int | None = Field(default=None, ge=1, le=200, description="召回深度覆盖；不传用全局配置")
    rerank_enabled: bool | None = Field(default=None, description="是否重排覆盖；不传用全局配置")
    expand_context: bool | None = Field(default=None, description="是否补充同章节相邻切片作为上下文；不传用全局配置")


class RetrievedChunk(BaseModel):
    chunk_id: str
    document_id: str
    document_title: str
    kb_id: str
    content: str
    score: float = Field(description="排序依据的原始分数（稠密语义分或关键词分）")
    page_no: int | None = None
    section_path: str | None = None
    routes: list[str] = Field(default_factory=list, description="命中该切片的召回通道")
    rrf_score: float | None = Field(default=None, description="多路融合后的排名分")
    rerank_score: float | None = Field(default=None, description="重排模型打分；未启用重排时为空")
    retrieval_note: str | None = Field(default=None, description="机器生成的检索辅助说明（如图文摘要）")
    images: list[str] = Field(default_factory=list, description="本切片关联图片的访问地址")
    section_context: str | None = Field(
        default=None, description="同一章节内与命中切片相邻的正文（虚拟父块），不含命中切片自身")


class RouteStat(BaseModel):
    name: str
    hit_count: int
    weight: float


class SearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    chunks: list[RetrievedChunk]
    took_ms: int
    routes: list[RouteStat] = Field(default_factory=list, description="本次参与融合的召回通道")
    rerank_applied: bool = False
