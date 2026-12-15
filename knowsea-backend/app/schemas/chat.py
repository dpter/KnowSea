"""问答请求与响应。"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.retrieval import RetrievedChunk


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    knowledge_base_ids: list[str] = Field(default_factory=list)
    session_id: Optional[str] = None
    top_k: int = Field(default=8, ge=1, le=50)
    with_citations: bool = True
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"


class Citation(BaseModel):
    document_id: str
    chunk_id: str
    document_title: str
    loc: str
    score: float
    content: str
    images: list[str] = Field(default_factory=list, description="该引用关联的图片地址")


class TraceStep(BaseModel):
    stage: str
    detail: str
    cost_ms: int


class ChatResponse(BaseModel):
    user_message_id: str
    assistant_message_id: str
    session_id: str
    answer: str
    refused: bool = False
    refuse_reason: Optional[str] = None
    citations: list[Citation]
    retrieved: list[RetrievedChunk]
    trace: list[TraceStep]
    model: str
    token: int
    latency_ms: int


class FeedbackCreate(BaseModel):
    question: str
    answer: Optional[str] = None
    feedback_type: Literal["like", "dislike", "correct", "miss", "handoff"]
    session_id: Optional[str] = None
    message_id: Optional[str] = None
    correction: Optional[str] = Field(default=None, max_length=4000)
    kb_id: Optional[str] = None
    issue_type: Optional[str] = None
    source: str = "chat"


class SessionRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)
