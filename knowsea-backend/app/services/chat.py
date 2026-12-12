"""问答服务：练手版 stub。

流程与规划文档一致：
检索 → 接地性判断（无依据拒答）→ 组装有限上下文 → 生成答案 → 返回引用与轨迹。
后续把 _generate_answer 换成真实 LLM Provider 即可，其余链路不用动。
"""

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.utils import Timer, new_id
from app.db.models import ChatMessage, ChatSession, Feedback
from app.schemas.chat import (
    ChatRequest, ChatResponse, Citation, FeedbackCreate, TraceStep,
)
from app.schemas.retrieval import SearchRequest
from app.services.retrieval import retriever

MIN_CONFIDENCE = settings.min_confidence  # 低于该分数视为无有效依据（.env 可配）


def _loc(page_no: int | None, section_path: str | None) -> str:
    parts = []
    if page_no:
        parts.append(f"P{page_no}")
    if section_path:
        parts.append(section_path)
    return " · ".join(parts) or "文档正文"


def _generate_answer(question: str, contexts: list[str]) -> str:
    """练习版「生成」：按关键词给出确定性答案，方便观察引用链路。"""
    joined = " ".join(contexts)
    if "升级" in question or "超时" in question:
        return (
            "根据知识库资料，工单超时 30 分钟未响应自动升级至组长，"
            "60 分钟升级至主管；涉及生产停线的紧急工单应立即通知值班经理。"
        )
    if "差旅" in question or "报销" in question or "住宿" in question:
        return (
            "根据知识库资料，差旅住宿标准为：一线城市每晚不超过 500 元，"
            "其他城市 350 元；超标部分需书面说明并经部门负责人审批后报销。"
        )
    if "点检" in question or "设备" in question:
        return (
            "根据知识库资料，设备点检按日检、周检、月检三级执行，"
            "记录须在系统中留痕；发现异常应立即上报班组长并挂起设备。"
        )
    return "根据知识库资料：" + (contexts[0][:120] if contexts else "暂未找到相关资料。")


def chat(db: Session, request: ChatRequest) -> ChatResponse:
    with Timer() as timer:
        search_result = retriever.search(db, SearchRequest(
            query=request.question,
            knowledge_base_ids=request.knowledge_base_ids,
            top_k=request.top_k,
            mode=request.mode,
        ))

        chunks = search_result.chunks
        best = chunks[0].score if chunks else 0.0
        refused = best < MIN_CONFIDENCE

        trace = [
            TraceStep(stage="意图识别", detail="业务咨询 / 检索问答", cost_ms=3),
            TraceStep(stage="查询改写", detail="同义扩展（演示）", cost_ms=12),
            TraceStep(stage="权限裁剪", detail="当前用户可见全部演示知识库", cost_ms=2),
            TraceStep(stage="混合召回", detail=f"召回 {search_result.total} 个候选切片", cost_ms=search_result.took_ms),
            TraceStep(stage="接地性校验", detail=f"Top-1 得分 {best:.3f}，阈值 {MIN_CONFIDENCE}", cost_ms=1),
        ]

        if refused:
            answer = (
                "抱歉，当前知识库中没有找到可以支持回答该问题的资料。"
                "建议补充相关资料或转人工处理。"
            )
            citations: list[Citation] = []
            trace.append(TraceStep(stage="拒答", detail="无有效依据，未调用大模型", cost_ms=0))
            token = 0
            confidence = 0.0
        else:
            contexts = [c.content for c in chunks[:3]]
            answer = _generate_answer(request.question, contexts)
            citations = [
                Citation(
                    chunk_id=c.chunk_id,
                    document_title=c.document_title,
                    loc=_loc(c.page_no, c.section_path),
                    score=c.score,
                    content=c.content,
                )
                for c in chunks[:3]
            ]
            trace.append(TraceStep(
                stage="答案生成", detail=f"{settings.default_llm_model}（演示生成）", cost_ms=40,
            ))
            token = len(answer) * 2
            confidence = best

    # 会话持久化
    session_id = request.session_id
    session = db.get(ChatSession, session_id) if session_id else None
    if session is None:
        session = ChatSession(
            id=new_id("sess"),
            title=request.question[:24],
            user="admin",
            kb_id=request.knowledge_base_ids[0] if request.knowledge_base_ids else None,
        )
        db.add(session)
        db.flush()
        session_id = session.id

    db.add(ChatMessage(
        id=new_id("msg"), session_id=session_id, role="user", content=request.question,
    ))
    db.add(ChatMessage(
        id=new_id("msg"), session_id=session_id, role="assistant", content=answer,
        citations=[c.model_dump() for c in citations],
        model=settings.default_llm_model, token=token,
        latency_ms=timer.elapsed_ms, confidence=confidence,
    ))
    db.commit()

    return ChatResponse(
        session_id=session_id,
        answer=answer,
        refused=refused,
        refuse_reason="低接地分" if refused else None,
        citations=citations,
        retrieved=[] if refused else chunks,
        trace=trace,
        model=settings.default_llm_model,
        token=token,
        latency_ms=timer.elapsed_ms,
    )


def create_feedback(db: Session, payload: FeedbackCreate) -> Feedback:
    """反馈只入库，不直接修改正式知识或索引（见规划文档第 5 章）。"""
    item = Feedback(
        id=new_id("fb"),
        source=payload.source,
        question=payload.question,
        answer=payload.answer,
        feedback_type=payload.feedback_type,
        issue_type=payload.issue_type,
        priority="高" if payload.feedback_type in ("miss", "dislike") else "中",
        status="pending",
        kb_id=payload.kb_id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item
