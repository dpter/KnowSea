"""可选视觉增强：仅处理解析包中的受限图片，原文不被摘要改写。"""
import base64
from dataclasses import replace

import httpx

from app.core.config import settings
from app.integrations.parsers.base import ParsedDocument


def enrich_images(parsed: ParsedDocument) -> ParsedDocument:
    if not settings.openai_base_url or not settings.openai_api_key:
        raise ValueError("图片增强需要配置 OPENAI_BASE_URL 和 OPENAI_API_KEY")
    descriptions: dict[str, str] = {}
    with httpx.Client(timeout=45, trust_env=False) as client:
        for ref, payload in parsed.images.items():
            if payload.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "image/png"
            elif payload.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            else:
                continue
            data = base64.b64encode(payload).decode("ascii")
            response = client.post(settings.openai_base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"}, json={
                    "model": settings.vl_model, "max_tokens": 400, "messages": [{"role": "user", "content": [
                        {"type": "text", "text": "描述图中的可见事实，保留型号、数值与步骤，不确定的内容不要猜测。"},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}},
                    ]}],
                })
            if not response.is_success:
                raise RuntimeError(f"视觉模型调用失败（HTTP {response.status_code}）")
            note = response.json()["choices"][0]["message"]["content"]
            if isinstance(note, str) and note.strip():
                descriptions[ref] = "图像摘要（机器生成）：" + note.strip()[:1200]
    return replace(parsed, blocks=[replace(block, retrieval_note=descriptions.get(block.image_ref))
                                   for block in parsed.blocks])
