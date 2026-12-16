"""登录与身份接口。"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_scope
from app.core.auth import AccessScope, issue_token, verify_password
from app.core.errors import UnauthorizedError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import User
from app.services.access import MINIMUM, can, event, resolve

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class Rights(BaseModel):
    platform: bool = False
    permissions: list[str]
    roles: list[str]
    resources: dict[str, list[str]]


def rights(scope):
    from app.db.platform_schema import platform_enabled
    return dict(platform=platform_enabled() and 'revision' in scope.extra,
        permissions=scope.extra.get("permissions", ["*"] if scope.is_admin else ["ask", "read"]),
        roles=scope.extra.get("roles", [scope.role]),
        resources={k: [a for a in MINIMUM if can(scope, a, k)] for k in scope.kb_ids or []},
    )


class LoginResponse(Rights):
    token: str
    username: str
    display_name: str | None = None
    role: str
    kb_ids: list[str] = Field(default_factory=list)
    security_levels: list[str] = Field(default_factory=list)


class MeResponse(Rights):
    user_id: str
    username: str
    role: str
    is_admin: bool
    kb_ids: list[str] = Field(default_factory=list)
    security_levels: list[str] = Field(default_factory=list)


@router.post("/login", response_model=LoginResponse, summary="登录换取令牌")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == payload.username))
    # 用户不存在时也走一次口令校验，避免用响应时间区分账号是否存在
    stored = user.password_hash if user else "pbkdf2$240000$00$00"
    if not verify_password(payload.password, stored) or user is None or not user.is_active:
        raise UnauthorizedError("用户名或口令不正确")

    scope = resolve(db, user)
    token = issue_token({"sub": user.id, "rev": scope.extra.get("revision")})
    event(db, user.id, "login", user.username)
    result = LoginResponse(
        token=token,
        username=user.username,
        display_name=user.display_name,
        role=scope.role,
        kb_ids=scope.kb_ids or [],
        security_levels=scope.security_levels or [],
        **rights(scope),
    )
    db.commit()
    return result


@router.get("/me", response_model=MeResponse, summary="当前身份与可见范围")
def me(scope: AccessScope = Depends(current_scope)):
    return MeResponse(
        user_id=scope.user_id,
        username=scope.username,
        role=scope.role,
        is_admin=scope.is_admin,
        **rights(scope),
        kb_ids=scope.kb_ids or [],
        security_levels=scope.security_levels or [],
    )


def ensure_user(db: Session, username: str, password: str, **fields) -> User:
    """幂等创建用户（供种子数据与运维脚本使用）。"""
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        user = User(id=new_id("usr"), username=username, password_hash=password_hash_of(password), **fields)
        db.add(user)
    return user


def password_hash_of(password: str) -> str:
    from app.core.auth import hash_password

    return hash_password(password)
