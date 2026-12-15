"""OpenAI 兼容的大模型客户端（httpx，不引入额外 SDK）。

统一入口给四处使用：
  - 问答生成（app.services.chat）
  - 查询理解：改写 / 意图 / 过滤条件（app.services.query_understanding）
  - 入库情境增强（app.import_process.context）
  - 评测的 LLM-as-judge（app.services.evaluation）

模型由注册表按场景解析（见 app.lm.registry）：主用不可用时自动走降级实例，
注册表没有配置时回落到环境变量。调用方不需要关心用的是哪个端点。

配置缺失或全部候选都失败时抛 LLMError，由调用方决定降级策略；不做静默吞异常。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from contextlib import ExitStack
from typing import Any, Iterable

import httpx

from app.core.config import settings
from app.services.billing import parse_usage
from app.core.logging_utils import safe_str
from app.lm.registry import ResolvedModel, resolve_chain

logger = logging.getLogger("knowsea.llm")

_client: httpx.Client | None = None
_client_lock = threading.Lock()


class LLMError(RuntimeError):
    """大模型不可用或返回了无法使用的结果。"""


def llm_available(scene: str = "chat") -> bool:
    if not settings.llm_enabled:
        return False
    return any(candidate.usable for candidate in resolve_chain(scene))


def _endpoint(base_url: str) -> str:
    return base_url.rstrip("/") + "/chat/completions"


def _candidates(scene: str, model: str | None) -> list[ResolvedModel]:
    chain = resolve_chain(scene)
    if model:
        # 显式指定模型时只改模型标识，端点仍按场景路由
        chain = [ResolvedModel(**{**c.__dict__, "model": model}) for c in chain]
    return [c for c in chain if c.usable]


def _payload(candidate: ResolvedModel, messages: list[dict[str, str]],
             temperature: float | None, max_tokens: int | None, stream: bool) -> dict[str, Any]:
    return {
        "model": candidate.model,
        "messages": messages,
        "max_tokens": max_tokens or candidate.max_tokens,
        "temperature": candidate.temperature if temperature is None else temperature,
        **({"stream": True, "stream_options": {"include_usage": True}} if stream else {}),
        **(candidate.extra_params or {}),
    }


def _headers(candidate: ResolvedModel) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if candidate.api_key:
        headers["Authorization"] = f"Bearer {candidate.api_key}"
    return headers


def _shared_client() -> httpx.Client:
    """进程级共享 HTTP 客户端：复用连接池。

    每次调用都新建 Client 会重做一遍 TCP + TLS 握手；一次问答要走查询理解、
    生成、可能还有裁判，降级重试时还要乘上候选数，浪费很明显。
    trust_env=False：绕开系统代理，避免签名/鉴权头被改写。
    """
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = httpx.Client(trust_env=False)
    return _client


def _post(candidate: ResolvedModel, payload: dict[str, Any], timeout: int | None) -> httpx.Response:
    return _shared_client().post(
        _endpoint(candidate.base_url), headers=_headers(candidate), json=payload,
        timeout=timeout or candidate.timeout,
    )


def complete_with_info(
    messages: list[dict[str, str]],
    *,
    scene: str = "chat",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
    info: dict | None = None,
) -> tuple[str, ResolvedModel, int]:
    """非流式补全，返回 (正文, 实际使用的模型配置, 真实 token 数)。

    主用不可用时会降级，调用方必须用返回的实例上报模型名，
    否则会出现"回答来自降级模型、却报主用模型名"的误导。
    token 数取接口返回的 usage；拿不到时为 0，调用方不要再用字数估算冒充。
    """
    candidates = _candidates(scene, model)
    if not candidates:
        raise LLMError("大模型未配置或已关闭")

    last_error: Exception | None = None
    for index, candidate in enumerate(candidates):
        try:
            response = _post(candidate, _payload(candidate, messages, temperature, max_tokens, False), timeout)
            if not response.is_success:
                raise LLMError(f"大模型返回 HTTP {response.status_code}")
            body = response.json()
            content = body["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise LLMError("大模型返回了空内容")
            if index > 0:
                logger.warning("场景 %s 已降级到模型 %s", scene, candidate.model)
            tokens, inp, out = parse_usage(body.get("usage"))
            if info is not None:
                info["breakdown"] = (inp, out)
            return content.strip(), candidate, tokens
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, LLMError) as exc:
            last_error = exc
            logger.warning("模型 %s 调用失败：%s", candidate.model, safe_str(exc))
    raise LLMError(f"大模型调用失败：{safe_str(last_error)}")


def complete(
    messages: list[dict[str, str]],
    *,
    scene: str = "chat",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> str:
    """一次非流式补全，返回助手文本；主用失败自动尝试降级实例。"""
    text, _, _ = complete_with_info(messages, scene=scene, model=model,
                                    temperature=temperature, max_tokens=max_tokens, timeout=timeout)
    return text


def stream(
    messages: list[dict[str, str]],
    *,
    scene: str = "chat",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
    info: dict | None = None,
) -> Iterable[str]:
    """流式补全，逐段产出文本增量；调用方负责消费。

    流式一旦开始输出就不能再换模型重试，因此只在首个字节到达前允许降级。
    """
    candidates = _candidates(scene, model)
    if not candidates:
        raise LLMError("大模型未配置或已关闭")

    last_error: Exception | None = None
    for candidate in candidates:
        emitted = False
        try:
            payload = _payload(candidate, messages, temperature, max_tokens, True)
            with ExitStack() as stack:
                def request():
                    return stack.enter_context(_shared_client().stream(
                        "POST", _endpoint(candidate.base_url), headers=_headers(candidate),
                        json=payload.copy(), timeout=timeout or candidate.timeout))

                response = request()
                # 部分兼容服务拒绝 stream_options；仅在 HTTP 明确拒绝、尚未出字时重试。
                if not response.is_success and response.status_code in (400, 422) and "stream_options" in payload:
                    stack.close()
                    payload.pop("stream_options")
                    response = request()
                if not response.is_success:
                    raise LLMError(f"大模型返回 HTTP {response.status_code}")
                if info is not None:
                    info.pop("breakdown", None)
                    info.update(model=candidate, tokens=0)
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        if not emitted:
                            raise LLMError("大模型返回了空内容")
                        return
                    try:
                        packet = json.loads(chunk)
                        if info is not None and isinstance(packet, dict) and packet.get("usage"):
                            info["tokens"], inp, out = parse_usage(packet["usage"])
                            if inp is not None:
                                info["breakdown"] = (inp, out)
                            else:
                                info.pop("breakdown", None)
                        delta = packet["choices"][0].get("delta", {})
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        emitted = True
                        yield piece
            raise LLMError("模型流未正常结束")
        except (httpx.HTTPError, LLMError) as exc:
            last_error = exc
            if emitted:
                raise LLMError(f"大模型流式中断：{safe_str(exc)}") from exc
            logger.warning("模型 %s 流式调用失败：%s", candidate.model, safe_str(exc))
    raise LLMError(f"大模型流式调用失败：{safe_str(last_error)}")


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def complete_json(
    messages: list[dict[str, str]],
    *,
    scene: str = "query_understanding",
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    """要求模型返回 JSON 对象；容忍代码围栏和前后多余文字。"""
    text = complete(messages, scene=scene, model=model, temperature=temperature,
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
