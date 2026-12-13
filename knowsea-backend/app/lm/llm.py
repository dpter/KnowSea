"""OpenAI 兼容的大模型客户端（httpx，不引入额外 SDK）。

统一入口给三处使用：
  - 问答生成（app.services.chat）
  - 查询理解：改写 / 意图 / 过滤条件（app.services.query_understanding）
  - 评测的 LLM-as-judge（app.services.evaluation）

配置缺失或调用失败时抛 LLMError，由调用方决定降级策略；不做静默吞异常。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Iterable

import httpx

from app.core.config import settings
from app.core.logging_utils import safe_str

logger = logging.getLogger("knowsea.llm")


class LLMError(RuntimeError):
    """大模型不可用或返回了无法使用的结果。"""


def llm_available() -> bool:
    return bool(settings.llm_enabled and settings.openai_base_url and settings.openai_api_key)


def _endpoint() -> str:
    return settings.openai_base_url.rstrip("/") + "/chat/completions"


def complete(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> str:
    """一次非流式补全，返回助手文本。"""
    if not llm_available():
        raise LLMError("大模型未配置或已关闭")
    payload: dict[str, Any] = {
        "model": model or settings.default_llm_model,
        "messages": messages,
        "max_tokens": max_tokens or settings.llm_max_tokens,
        "temperature": settings.llm_default_temperature if temperature is None else temperature,
    }
    try:
        # trust_env=False：绕开系统代理，避免签名/鉴权头被改写
        with httpx.Client(timeout=timeout or settings.llm_timeout, trust_env=False) as client:
            response = client.post(
                _endpoint(),
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json=payload,
            )
    except Exception as exc:
        raise LLMError(f"大模型调用失败：{safe_str(exc)}") from exc

    if not response.is_success:
        raise LLMError(f"大模型返回 HTTP {response.status_code}：{response.text[:200]}")
    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("大模型响应结构不符合预期") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMError("大模型返回了空内容")
    return content.strip()


def stream(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> Iterable[str]:
    """流式补全，逐段产出文本增量；调用方负责消费。"""
    if not llm_available():
        raise LLMError("大模型未配置或已关闭")
    payload: dict[str, Any] = {
        "model": model or settings.default_llm_model,
        "messages": messages,
        "max_tokens": max_tokens or settings.llm_max_tokens,
        "temperature": settings.llm_default_temperature if temperature is None else temperature,
        "stream": True,
    }
    try:
        with httpx.Client(timeout=timeout or settings.llm_timeout, trust_env=False) as client:
            with client.stream(
                "POST", _endpoint(),
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json=payload,
            ) as response:
                if not response.is_success:
                    raise LLMError(f"大模型返回 HTTP {response.status_code}")
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        return
                    try:
                        delta = json.loads(chunk)["choices"][0].get("delta", {})
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue
                    piece = delta.get("content")
                    if piece:
                        yield piece
    except LLMError:
        raise
    except Exception as exc:
        raise LLMError(f"大模型流式调用失败：{safe_str(exc)}") from exc


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def complete_json(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    """要求模型返回 JSON 对象；容忍代码围栏和前后多余文字。"""
    text = complete(messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, timeout=timeout)
    cleaned = _FENCE.sub("", text.strip()).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise LLMError("大模型未返回可解析的 JSON")
        try:
            parsed = json.loads(cleaned[start:end + 1])
        except ValueError as exc:
            raise LLMError("大模型返回的 JSON 无法解析") from exc
    if not isinstance(parsed, dict):
        raise LLMError("大模型返回的 JSON 不是对象")
    return parsed
