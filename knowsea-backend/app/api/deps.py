"""路由依赖：把认证态转成访问范围，供各接口做权限裁剪。"""

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import AccessScope, extract_token, verify_token
from app.core.config import settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.db.base import get_db
from app.db.models import User
from app.services.access import require, resolve


def _is_image_request(request: Request) -> bool:
    """只有图片读取接口允许从查询参数取令牌：<img src> 带不了请求头。"""
    return "/images/" in request.url.path


def current_scope(request: Request, db: Session = Depends(get_db)) -> AccessScope:
    """解析令牌并返回访问范围。

    鉴权失败一律 401（fail closed）：拿不到身份就拒绝，绝不退化成匿名全量访问。
    """
    if not settings.auth_enabled:
        # 仅本地调试使用；生产环境必须打开鉴权
        return AccessScope(user_id="dev", username="dev", role="admin", is_admin=True)

    payload = verify_token(extract_token(request, allow_query_param=_is_image_request(request)))
    if not payload:
        raise UnauthorizedError()

    user = db.get(User, str(payload.get("sub") or ""))
    if user is None or not user.is_active:
        raise UnauthorizedError("账号不存在或已停用")
    scope = resolve(db, user)
    if scope.extra.get("revision") != payload.get("rev"):
        raise UnauthorizedError("登录状态已更新，请重新登录")
    return scope


def permission(action: str):
    def check(scope: AccessScope = Depends(current_scope)):
        require(scope, action)
        return scope

    return check


def require_admin(scope: AccessScope = Depends(current_scope)) -> AccessScope:
    if not scope.is_admin:
        raise ForbiddenError("需要管理员权限")
    return scope
