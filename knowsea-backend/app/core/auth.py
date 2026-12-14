"""鉴权与访问范围。

设计要点：
  - 权限过滤必须下推到检索层：越权切片不能进入候选集，更不能进入大模型上下文。
  - 鉴权异常一律 fail closed：拿不到身份时拒绝访问，而不是放开检索。
  - AccessScope 由服务端根据认证态构造，绝不接受客户端传入的权限参数。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from app.core.config import settings
from app.core.logging_utils import safe_str

logger = logging.getLogger("knowsea.auth")


@dataclass
class AccessScope:
    """一次请求的可见范围，由认证态推导。"""

    user_id: str = ""
    username: str = ""
    role: str = "user"
    # None 表示不限制知识库；空集合表示无任何可见知识库
    kb_ids: list[str] | None = None
    security_levels: list[str] | None = None
    departments: list[str] | None = None
    is_admin: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def unrestricted(self) -> bool:
        return self.is_admin or (self.kb_ids is None and self.security_levels is None)

    def restrict_kb_ids(self, requested: list[str] | None) -> list[str] | None:
        """把请求里的知识库范围与用户可见范围求交集。

        用户没有任何可见知识库时返回空列表，调用方必须据此短路成"无结果"，
        而不是把它当成"不限制"。
        """
        if self.is_admin:
            return requested or None
        allowed = self.kb_ids
        if allowed is None:
            return requested or None
        if not requested:
            return list(allowed)
        return [kb for kb in requested if kb in set(allowed)]

    def denies_all(self) -> bool:
        """用户没有任何可见范围时，检索必须直接返回空。"""
        return not self.is_admin and self.kb_ids is not None and not self.kb_ids


# ---------- 令牌 ----------

def _secret() -> bytes:
    return settings.auth_token_secret.encode("utf-8") or _ephemeral_secret


# 未配置固定密钥时按进程随机生成：服务重启后旧令牌失效，比用固定默认值安全。
# 必须在导入时生成一次；惰性生成会让并发的首批请求各自生成一把密钥、互相验签失败。
_ephemeral_secret = secrets.token_bytes(32)

if not settings.auth_token_secret:
    logger.warning(
        "未配置 AUTH_TOKEN_SECRET，已生成进程级临时密钥；"
        "重启后需要重新登录，且加密入库的模型密钥重启后无法解密"
    )


def token_secret() -> bytes:
    """对外暴露令牌密钥，供密钥加解密等模块派生用途，避免各处重复实现。"""
    return _secret()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def issue_token(payload: dict[str, Any]) -> str:
    """签发 HMAC-SHA256 令牌；payload 需可 JSON 序列化。"""
    body = dict(payload)
    body.setdefault("iat", int(time.time()))
    body.setdefault("exp", int(time.time()) + settings.auth_token_ttl_hours * 3600)
    raw = _b64(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    signature = _b64(hmac.new(_secret(), raw.encode("ascii"), hashlib.sha256).digest())
    return f"{raw}.{signature}"


def verify_token(token: str) -> dict[str, Any] | None:
    """校验令牌并返回 payload；签名不符、格式错误或已过期都返回 None。"""
    if not token or "." not in token:
        return None
    raw, _, signature = token.partition(".")
    try:
        expected = _b64(hmac.new(_secret(), raw.encode("ascii"), hashlib.sha256).digest())
    except Exception as exc:
        logger.warning("令牌签名计算失败：%s", safe_str(exc))
        return None
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        payload = json.loads(_unb64(raw).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and exp < time.time():
        return None
    return payload


# ---------- 口令 ----------

def hash_password(password: str, salt: str | None = None) -> str:
    """PBKDF2-HMAC-SHA256 口令散列，格式：pbkdf2$<迭代>$<salt>$<hash>。"""
    salt = salt or secrets.token_hex(16)
    iterations = 240_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return f"pbkdf2${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt, digest = stored.split("$", 3)
    except ValueError:
        return False
    if scheme != "pbkdf2":
        return False
    try:
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), int(iterations)
        ).hex()
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(candidate, digest)


# ---------- 身份与访问范围 ----------

def scope_for_user(user: Any) -> AccessScope:
    """由用户记录推导访问范围；权限只能来自服务端数据，不能来自请求参数。"""
    is_admin = user.role == "admin"
    kb_ids = [str(k) for k in (user.kb_ids or [])]
    levels = [str(s) for s in (user.security_levels or [])]
    return AccessScope(
        user_id=user.id,
        username=user.username,
        role=user.role,
        kb_ids=None if is_admin else kb_ids,
        security_levels=None if is_admin else (levels or ["公开"]),
        departments=None,
        is_admin=is_admin,
    )


def extract_token(request: Any, *, allow_query_param: bool = False) -> str:
    header = request.headers.get("Authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    api_key = (request.headers.get("X-API-Key") or "").strip()
    if api_key:
        return api_key
    # <img src> 无法带请求头，只有图片接口允许用查询参数传令牌。
    # 全站放开会让令牌落进访问日志、代理日志和浏览器历史。
    if allow_query_param:
        return (request.query_params.get("token") or "").strip()
    return ""
