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
import math
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.errors import ForbiddenError
from app.core.logging_utils import safe_str
from app.db.models import EvaluationCase, User
from app.lm.llm import LLMError, complete_json, llm_available
from app.schemas.retrieval import SearchRequest, SearchResponse
from app.services import retrieval_config
from app.services.access import case_sources, eval_allowed, resolve
from app.services.chat import Generation, answer_from_chunks, plan_refusal
from app.services.query_understanding import QueryPlan, understand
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
    """调用裁判模型；失败时返回 None。调用方负责先确认裁判可用。"""
    payload = (
        f"【问题】\n{question}\n\n【参考资料】\n{context or '（无）'}\n\n"
        f"【系统答案】\n{answer}\n\n【期望答案】\n{expected or '（无）'}"
    )
    try:
        result = complete_json(
            [{"role": "system", "content": JUDGE_PROMPT},
             {"role": "user", "content": payload}],
            scene="judge",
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
            number = float(value)
            scores[key] = max(0.0, min(1.0, number)) if math.isfinite(number) else None
        except (TypeError, ValueError):
            scores[key] = None
    scores["reason"] = str(result.get("reason") or "")[:200]
    return scores


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _actual_action(plan: QueryPlan, generation: Generation | None) -> str | None:
    if generation is None:
        return None
    if generation.refused:
        return "clarify" if plan.searchable and plan.clarify else "refuse"
    return "excerpt" if generation.model == "fallback-echo" else "answer"


def evaluate_cases(
    cases: list[EvaluationCase],
    kb_ids: list[str],
    config_snapshot: dict[str, Any],
    access: AccessScope,
    session_factory: Callable[[], Session],
    on_progress: Callable[[int], None],
) -> dict[str, Any]:
    """计算检索及生成指标；用例是已脱离会话的快照，由调用方管理任务状态。"""
    started = time.perf_counter()
    # 裁判可用性只探测一次：llm_available 会解析模型调用链，
    # 放在循环里等于每个用例都白付一遍路由查询和密钥派生
    mode = config_snapshot.get("evaluation_mode", "end_to_end")
    with_answer = mode == "end_to_end"
    judge_ready = with_answer and llm_available("judge")

    # 旧任务可能只存了档位；新任务已在入队时冻结全部参数，不回读当前配置。
    effective = retrieval_config.merge_config(config_snapshot.get("depth"), config_snapshot)

    retrieval_eligible = 0
    recall_hits: list[float] = []
    reciprocal_ranks: list[float] = []
    hit_flags: list[float] = []
    judge_scores: dict[str, list[float]] = {
        "faithfulness": [], "answer_relevancy": [],
        "context_precision": [], "context_recall": [],
    }
    refusal_flags: list[float] = []
    details: list[dict[str, Any]] = []

    for index_done, case in enumerate(cases, start=1):
        source_ids = []
        if 'tiers' in access.extra:
            with session_factory() as db:
                access = resolve(db, db.get(User, access.user_id))
                sources = case_sources(db, access, [case.id])
                if not eval_allowed(access, kb_ids) or case.id not in sources:
                    raise ForbiddenError()
                source_ids = sources[case.id]
        expected = {str(x).strip() for x in (case.expected_docs or []) if x and str(x).strip()}
        plan = understand(case.question, []) if with_answer else QueryPlan(case.question, case.question)
        generation = plan_refusal(plan)
        if generation:
            result = SearchResponse(query=plan.rewritten, mode="hybrid", total=0, chunks=[], took_ms=0)
        else:
            request = retrieval_config.apply_to_search(effective, SearchRequest(
                query=plan.rewritten, knowledge_base_ids=kb_ids, filters=plan.filters))
            with session_factory() as db:
                result = retriever.search(db, request, access=access)
        chunks = result.chunks

        # 检索指标按期望文档去重后计算，同一个文档的多个切片不能重复加分
        # （否则一个文档命中 3 个切片、期望 2 个文档时会算出 Recall = 1.5）。
        # 只看前 TOP_K 条：字段名叫 recall_at_5，就不能拿 top_k=8/12 的结果去算，
        # 否则换档位评测时指标口径会跟着漂，历次趋势没法比
        matched_docs: dict[str, int] = {}
        for index, chunk in enumerate(chunks[:TOP_K], start=1):
            for target in expected:
                if (chunk.chunk_id == target or chunk.document_id == target
                        or chunk.document_title == target):
                    matched_docs.setdefault(target, index)
        # 普通题缺少来源标注算缺测。无来源的应拒答题不适用检索指标；
        # 显式标注了来源的边界题仍按原口径计分。
        expect_refuse = bool(case.should_refuse)
        if expected or not expect_refuse:
            retrieval_eligible += 1
        if expected:
            ranks = list(matched_docs.values())
            hit_flags.append(1.0 if matched_docs else 0.0)
            recall_hits.append(len(matched_docs) / len(expected))
            reciprocal_ranks.append(1.0 / min(ranks) if ranks else 0.0)
        if with_answer and not generation:
            generation = answer_from_chunks(case.question, chunks)
        scores = None
        judge_status = "unavailable" if with_answer else None
        if judge_ready and generation:
            scores = _judge(case.question, generation.answer, generation.context, case.expected_answer or "")
            judge_status = "failed"
            if scores:
                scored = [key for key in judge_scores if scores.get(key) is not None]
                for key in scored:
                    judge_scores[key].append(float(scores[key]))
                if scored:
                    judge_status = "complete" if len(scored) == len(judge_scores) else "partial"

        # 保留原二元拒答指标；澄清、原文回放等实际动作在明细中单列。
        if generation:
            refusal_flags.append(float(generation.refused == expect_refuse))

        details.append({
            "case_id": case.id,
            "question": case.question,
            "expected_docs": sorted(expected),
            "missed_docs": sorted(expected.difference(matched_docs)) if expected else None,
            "document_ids": sorted({c.document_id for c in chunks}.union(source_ids)),
            "retrieved": [c.chunk_id for c in chunks],
            # 逐条明细用：实际召回的前几条和正确来源的最好排名，便于区分"没召回"与"排序靠后"
            "hits": [{"chunk_id": c.chunk_id, "document_title": c.document_title, "score": c.score}
                     for c in chunks[:TOP_K]],
            "rank": min(matched_docs.values()) if matched_docs else None,
            "routes": [r.name for r in result.routes],
            "rerank_applied": result.rerank_applied,
            "query": plan.rewritten, "filters": plan.filters, "query_degraded": plan.degraded,
            "model": generation.model if generation else None,
            "notes": generation.notes if generation else [],
            "answer": generation.answer[:500] if generation else None,
            "refused": generation.refused if generation else None,
            "should_refuse": expect_refuse,
            "actual_action": _actual_action(plan, generation),
            "judge_status": judge_status,
            "scores": scores,
        })
        on_progress(index_done)

    duration_ms = int((time.perf_counter() - started) * 1000)
    samples = {
        "recall_at_5": recall_hits, "mrr": reciprocal_ranks, "hit_rate": hit_flags,
        "refusal_accuracy": refusal_flags, "groundedness": judge_scores.pop("faithfulness"), **judge_scores,
    }
    stats = {}
    for key, values in samples.items():
        # coverage 仍以全题数为分母，避免改变历史趋势。eligible 只统计本指标应测题数。
        if key in ("recall_at_5", "mrr", "hit_rate"):
            eligible = retrieval_eligible
        else:
            eligible = len(cases) if with_answer else 0
        stats[key] = {
            "count": len(values), "coverage": round(len(values) / len(cases), 4) if cases else 0,
            "eligible": eligible, "missing": eligible - len(values),
        }
    return dict(
        config_snapshot={**config_snapshot, "evaluation_mode": mode, "effective": effective,
                         "judge_available": judge_ready, "metric_stats": stats},
        **{key: _mean(values) for key, values in samples.items()},
        case_count=len(cases), duration_ms=duration_ms, details=details,
    )
