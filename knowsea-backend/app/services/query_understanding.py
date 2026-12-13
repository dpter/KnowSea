"""查询理解：多轮指代消解 + 意图识别 + 过滤条件抽取。

用户不会按标准术语提问：会用简称、口语、错别字和指代（"上次那个权限改了以后…"）。
直接把原句向量化，检索效果会很差。本模块用小模型把问题改写成"独立可检索"的形式，
并抽出结构化过滤条件（部门、密级、版本、有效期）。

成本控制：只有存在对话历史或问题含指代/过短时才调用模型，
单轮清晰问题直接跳过，省掉约 400ms。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.core.config import settings
from app.core.logging_utils import safe_str
from app.lm.llm import LLMError, complete_json, llm_available

logger = logging.getLogger("knowsea.query")

INTENTS = {"knowledge_qa", "chitchat", "out_of_scope"}
ALLOWED_FILTERS = {"department", "security_level", "version", "valid_only"}

# 含指代或上下文依赖的信号：命中才值得花一次模型调用
_DEICTIC = re.compile(
    r"(这个|那个|它|他|她|它们|上次|之前|刚才|前面|上面|刚才说的|那呢|还有呢|继续|再说|它怎么|那怎么)"
    r"|(this|that|it|they|them|previous|earlier|above)",
    re.IGNORECASE,
)

# 句尾的宽泛提问："X怎么样"、"介绍一下X"、"说说X" 没有具体意图，
# 直接检索会让重排模型给出很低的分数并触发拒答；交给小模型澄清或补全维度
_VAGUE = re.compile(
    r"(怎么样|怎样|如何|什么情况|啥情况|介绍一下|说说看|讲讲|好用吗|值得买吗|有什么特点)[？?]?$"
)

SYSTEM_PROMPT = """你是企业知识库的查询理解模块。把用户问题改写成"脱离对话历史也能独立检索"的形式。

严格输出 JSON 对象，不要任何额外文字：
{
  "rewritten": "改写后的独立问题，保留原始意图和全部限定条件（时间、版本、对象、范围）",
  "intent": "knowledge_qa 或 chitchat 或 out_of_scope",
  "filters": {"department": "", "security_level": "", "version": "", "valid_only": true},
  "clarify": "问题歧义到无法检索时给出一句反问，否则为空字符串"
}

规则：
1. rewritten 必须补全指代（如"它"→具体对象），但不得添加用户没说过的条件。
2. 保留年份、版本号、编号等精确信息，丢失它们会召回错误版本。
3. filters 只填能从问题中明确推断的字段，推断不出就留空字符串。
4. 闲聊、问候、与企业知识无关的问题，intent 填 chitchat 或 out_of_scope。
5. 问题同时存在多个候选对象且无法判断时，clarify 给出一句反问。
6. 问题以"怎么样/如何/介绍一下"等宽泛问法结尾时，clarify 必须给出 2-4 个具体方向让用户选
   （如"您想了解产品规格、操作方法还是故障处理？"），不要只回答"介绍"；
   如果资料标题或上下文已经能确定意图，也可以把 rewritten 改写成一个具体维度的问题。"""


@dataclass
class QueryPlan:
    original: str
    rewritten: str
    intent: str = "knowledge_qa"
    filters: dict[str, Any] = field(default_factory=dict)
    clarify: str | None = None
    degraded: bool = False
    detail: str = ""

    @property
    def searchable(self) -> bool:
        return self.intent == "knowledge_qa"


def _history_text(history: list[dict[str, str]], limit: int = 6) -> str:
    rows = []
    for turn in history[-limit:]:
        role = "用户" if turn.get("role") == "user" else "助手"
        content = (turn.get("content") or "").strip().replace("\n", " ")
        if content:
            rows.append(f"{role}：{content[:300]}")
    return "\n".join(rows)


def needs_model(question: str, history: list[dict[str, str]]) -> bool:
    if not settings.query_understanding_enabled or not llm_available():
        return False
    if history:
        return True
    if len(question.strip()) < 6:
        return True
    return bool(_DEICTIC.search(question) or _VAGUE.search(question.strip()) or re.search(r"这款|这台|该设备", question))


def _clean_filters(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key in ALLOWED_FILTERS:
        value = raw.get(key)
        if value in (None, "", [], {}):
            continue
        if key == "valid_only":
            cleaned[key] = bool(value)
            continue
        if isinstance(value, (list, tuple)):
            values = [str(v)[:64] for v in value if str(v).strip()]
        else:
            values = [str(value)[:64]]
        # 版本只接受 V1.0 / 3.2 这类形式。产品型号（如 B3-520）不是版本，
        # 若当成版本过滤会把所有文档静默筛掉，表现为"明明有资料却答不出来"。
        if key == "version":
            values = [v for v in values if re.fullmatch(r"[vV]?\d+(?:\.\d+)*[a-zA-Z]?", v)]
        if key == "security_level":
            values = [v for v in values if v in {"公开", "内部", "机密"}]
        if values:
            cleaned[key] = values if isinstance(value, (list, tuple)) else values[0]
    return cleaned


def understand(
    question: str,
    history: list[dict[str, str]] | None = None,
) -> QueryPlan:
    """生成查询计划；模型不可用或失败时回退为原问题，保证链路不中断。"""
    history = history or []
    if not needs_model(question, history):
        return QueryPlan(original=question, rewritten=question, detail="无需改写")

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    history_text = _history_text(history)
    if history_text:
        messages.append({"role": "user", "content": f"对话历史：\n{history_text}"})
    messages.append({"role": "user", "content": f"当前问题：{question}"})

    try:
        result = complete_json(
            messages,
            model=settings.query_understanding_model or settings.llm_default_model,
            temperature=0.0,
            max_tokens=settings.query_understanding_max_tokens,
        )
    except LLMError as exc:
        logger.warning("查询理解失败，回退原问题：%s", safe_str(exc))
        return QueryPlan(original=question, rewritten=question, degraded=True,
                         detail="查询理解不可用")

    rewritten = result.get("rewritten")
    if not isinstance(rewritten, str) or not rewritten.strip():
        rewritten = question
    rewritten = rewritten.strip()[:400]

    intent = result.get("intent")
    if intent not in INTENTS:
        intent = "knowledge_qa"

    clarify = result.get("clarify")
    clarify = clarify.strip()[:200] if isinstance(clarify, str) and clarify.strip() else None

    # 宽泛问法必须有明确出口：模型偶尔不给 clarify，此时不能退化成"无依据"拒答，
    # 那会让用户以为知识库缺资料，实际只是问题太笼统。
    if _VAGUE.search(question.strip()) and not clarify:
        topic = _VAGUE.sub("", question.strip()).strip("，,、？? ") or question.strip()
        clarify = f"您想了解“{topic}”的哪方面？例如规格参数、操作方法、故障处理或质保政策。"

    return QueryPlan(
        original=question,
        rewritten=rewritten,
        intent=intent,
        filters=_clean_filters(result.get("filters")),
        clarify=clarify,
        detail="已改写" if rewritten != question else "未改写",
    )
