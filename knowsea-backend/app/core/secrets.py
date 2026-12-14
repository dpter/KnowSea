"""模型密钥的加密存储。

远程模型的 API Key 允许两种来源：
  1. 环境变量引用：数据库只存变量名，真实密钥由运行环境提供，不落库
  2. 页面填写：AES-GCM 加密后入库，密钥由 AUTH_TOKEN_SECRET 派生

无论哪种，接口响应都只回 `has_key`，永不回明文；日志里也不打印。
注意：未配置 AUTH_TOKEN_SECRET 时密钥按进程随机生成，重启后旧密文无法解开，
此时只能改用环境变量引用或重新填写。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from functools import lru_cache

from Crypto.Cipher import AES

from app.core.auth import token_secret

logger = logging.getLogger("knowsea.secrets")

_PREFIX = "v1"
_INFO = b"knowsea-model-api-key"


@lru_cache(maxsize=1)
def _key() -> bytes:
    """由令牌密钥派生独立的 32 字节加密密钥，不与签名共用同一把原始密钥。

    PBKDF2 十二万次迭代单次约 50-100ms，而派生结果在进程内恒定，
    不缓存会让每次解析模型路由都白付一遍这个开销。
    """
    return hashlib.pbkdf2_hmac("sha256", token_secret(), _INFO, 120_000, dklen=32)


def encrypt(plaintext: str) -> str:
    """加密明文，返回 `v1:<nonce>:<ciphertext+tag>`。"""
    nonce = os.urandom(12)
    cipher = AES.new(_key(), AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext.encode("utf-8"))
    blob = base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")
    return f"{_PREFIX}:{blob}"


def decrypt(ciphertext: str) -> str | None:
    """解密；格式不符或密钥不匹配时返回 None，由调用方降级处理。"""
    if not ciphertext or not ciphertext.startswith(f"{_PREFIX}:"):
        return None
    try:
        blob = base64.urlsafe_b64decode(ciphertext[len(_PREFIX) + 1:].encode("ascii"))
        nonce, payload = blob[:12], blob[12:]
        cipher = AES.new(_key(), AES.MODE_GCM, nonce=nonce)
        # pycryptodome 的 GCM 把 tag 放在密文末尾
        plain = cipher.decrypt_and_verify(payload[:-16], payload[-16:])
        return plain.decode("utf-8")
    except Exception as exc:
        logger.warning("模型密钥解密失败，可能是 AUTH_TOKEN_SECRET 已变更：%s", type(exc).__name__)
        return None


def is_encrypted(value: str) -> bool:
    return bool(value) and value.startswith(f"{_PREFIX}:")
