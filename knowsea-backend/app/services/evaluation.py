"""真实评测：检索指标 + 生成指标（LLM-as-judge）。

指标分两层，用来定位故障出在哪一环：
  检索层  Recall@5 / MRR / 命中率 —— 正确证据有没有进入候选集
  生成层  Faithfulness / Answer Relevancy —— 证据够了，答案有没有跑偏
  上下文  Context Precision / Recall —— 召回的内容干不干净、够不够
  边界题  拒答准确率 —— 库里没有依据时有没有老实拒答

关键设计：
  - 生成路径复用 app.services.chat.answer_from_chunks，评测衡量的就是线上真实行为
  - 陷阱题（should_refuse）必须存在，否则"什么都答"也能拿高分
  - 裁判失败时该用例的生成类指标记为 None，不参与均值，避免把接口故障算成质量分
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.logging_utils import safe_str
from app.core.utils import new_id
from app.db.models import EvaluationCase, EvaluationRun, EvaluationSet
from app.lm.llm import LLMError, complete_json, llm_available
from app.schemas.retrieval import SearchRequest
from app.services.chat import answer_from_chunks
from app.services.retrieval import retriever

logger = logging.getLogger("knowsea.evaluation")

TOP_K = 5

JUDGE_PROMPT = """你是 RAG 系统评测裁判。根据给定信息打分，严格输出 JSON，不要多余文字。

{
  "faithfulness": 0.0,
  "answer_relevancy": 0.0,
  "context_precision": 0.0,
  "context_recall": 0.0,
  "reason": "一句话说明主要问题"
}

打分标准（0-1，保留两位小数）：
- faithfulness：答案里的每个断言是否都能在参考资料中找到依据。出现资料外的内容或推断未标注则扣分。
- answer_relevancy：答案是否切题、是否直接回答了问题。答非所问、大段复述问题则扣分。
- context_precision：参考资料中真正有用的比例。大量无关内容混入则扣分。
- context_recall：参考资料是否覆盖了回答该问题所需的全部信息。缺少关键条件则扣分。
若资料为空，context_precision 与 context_recall 均给 0。"""


def _judge(question: str, answer: str, context: str, expected: str) -> dict[str, Any] | None:
    """调用裁判模型；不可用或失败时返回 None。"""
    if not llm_available():
        return None
    payload = (
        f"【问题】\n{question}\n\n【参考资料】\n{context or '（无）'}\n\n"
        f"【系统答案】\n{answer}\n\n【期望答案】\n{expected or '（无）'}"
    )
    try:
        result = complete_json(
            [{"role": "system", "content": JUDGE_PROMPT},
             {"role": "user", "content": payload}],
            model=settings.query_understanding_model or settings.llm_default_model,
            temperature=0.0,
            max_tokens=400,
        )
    except LLMError as exc:
        logger.warning("裁判模型调用失败：%s", safe_str(exc))
        return None

    scores: dict[str, Any] = {}
    for key in ("faithfulness", "answer_relevancy", "context_precision", "context_recall"):
        value = result.get(key)
        try:
            scores[key] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            scores[key] = None
    scores["reason"] = str(result.get("reason") or "")[:200]
    return scores


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def run_evaluation(
    db: Session,
    eval_set: EvaluationSet,
    config_snapshot: dict[str, Any],
    access: AccessScope | None = None,
) -> EvaluationRun:
    """对评测集跑一遍真实检索与生成，并落库指标。"""
    cases = db.query(EvaluationCase).filter(EvaluationCase.set_id == eval_set.id).all()
    started = time.perf_counter()

    recall_hits: list[float] = []
    reciprocal_ranks: list[float] = []
    hit_flags: list[float] = []
    judge_scores: dict[str, list[float]] = {
        "faithfulness": [], "answer_relevancy": [],
        "context_precision": [], "context_recall": [],
    }
    refusal_flags: list[float] = []
    details: list[dict[str, Any]] = []

    for case in cases:
        expected = {str(x) for x in (case.expected_docs or [])}
        result = retriever.search(db, SearchRequest(
            query=case.question,
            knowledge_base_ids=list(eval_set.kb_ids or []),
            top_k=TOP_K,
        ), access=access)
        chunks = result.chunks

        # 检索指标：期望文档 / 切片是否进入前 K
        ranks: list[int] = []
        for index, chunk in enumerate(chunks, start=1):
            if expected and (chunk.chunk_id in expected or chunk.document_id in expected):
                ranks.append(index)
        if expected:
            hit = 1.0 if ranks else 0.0
            hit_flags.append(hit)
            recall_hits.append(len(ranks) / len(expected) if expected else 0.0)
            reciprocal_ranks.append(1.0 / ranks[0] if ranks else 0.0)

        generation = answer_from_chunks(case.question, chunks)
        context = "\n\n".join(
            f"[{i}] 《{c.document_title}》\n{c.content}" for i, c in enumerate(generation.used, start=1)
        )

        scores = _judge(case.question, generation.answer, context, case.expected_answer or "")
        if scores:
            for key in judge_scores:
                if scores.get(key) is not None:
                    judge_scores[key].append(float(scores[key]))

        # 边界题：应当拒答；普通题：不应拒答
        expect_refuse = bool(case.should_refuse)
        refusal_flags.append(1.0 if generation.refused == expect_refuse else 0.0)

        details.append({
            "case_id": case.id,
            "question": case.question,
            "expected_docs": sorted(expected),
            "retrieved": [c.chunk_id for c in chunks],
            "routes": [r.name for r in result.routes],
            "rerank_applied": result.rerank_applied,
            "answer": generation.answer[:500],
            "refused": generation.refused,
            "should_refuse": expect_refuse,
            "scores": scores,
        })

    duration_ms = int((time.perf_counter() - started) * 1000)
    run = EvaluationRun(
        id=new_id("run"),
        set_id=eval_set.id,
        config_snapshot=config_snapshot,
        recall_at_5=_mean(recall_hits),
        mrr=_mean(reciprocal_ranks),
        hit_rate=_mean(hit_flags),
        groundedness=_mean(judge_scores["faithfulness"]),
        answer_relevancy=_mean(judge_scores["answer_relevancy"]),
        context_precision=_mean(judge_scores["context_precision"]),
        context_recall=_mean(judge_scores["context_recall"]),
        refusal_accuracy=_mean(refusal_flags),
        case_count=len(cases),
        duration_ms=duration_ms,
        details=details,
        status="completed",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    logger.info(
        "评测完成：set=%s cases=%d recall@5=%.3f mrr=%.3f faithfulness=%.3f 拒答准确率=%.3f",
        eval_set.id, len(cases), run.recall_at_5, run.mrr, run.groundedness, run.refusal_accuracy,
    )
    return run
