"""统一异常与错误响应结构。

所有业务错误抛 APIError，由全局异常处理器转成一致格式：
{
  "error": {"code": "KB_NOT_FOUND", "message": "知识库不存在", "details": null},
  "request_id": "..."
}
"""

import logging
from typing import Any

from fastapi import Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.config import settings

logger = logging.getLogger("knowsea.errors")


class APIError(Exception):
    """业务异常基类。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class NotFoundError(APIError):
    def __init__(self, resource: str, ident: Any) -> None:
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            code=f"{resource.upper()}_NOT_FOUND",
            message=f"{resource} 不存在：{ident}",
        )


class ConflictError(APIError):
    def __init__(self, message: str, code: str = "CONFLICT") -> None:
        super().__init__(status_code=status.HTTP_409_CONFLICT, code=code, message=message)


class BadRequestError(APIError):
    def __init__(self, message: str, code: str = "BAD_REQUEST") -> None:
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, code=code, message=message)


class UnauthorizedError(APIError):
    """未认证或凭证无效。鉴权失败必须拒绝访问，不能降级成匿名。"""

    def __init__(self, message: str = "未登录或登录已过期", code: str = "UNAUTHORIZED") -> None:
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, code=code, message=message)


class ForbiddenError(APIError):
    def __init__(self, message: str = "没有访问权限", code: str = "FORBIDDEN") -> None:
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, code=code, message=message)


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


def _payload(code: str, message: str, request: Request, details: Any = None) -> dict[str, Any]:
    return {
        "error": {"code": code, "message": message, "details": details},
        "request_id": _request_id(request),
    }


async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_payload(exc.code, exc.message, request, exc.details),
    )


def _validation_details(exc: RequestValidationError) -> list[dict[str, Any]]:
    # 自定义校验器的错误详情里带有异常对象，不能直接转 JSON
    details = []
    for item in exc.errors():
        context = item.get("ctx")
        if isinstance(context, dict) and "error" in context:
            item = {**item, "ctx": {key: value for key, value in context.items() if key != "error"}}
        # 限制值可能是 Decimal；不回显密钥、模型测试正文等原始入参。
        details.append(jsonable_encoder({k: v for k, v in item.items() if k != 'input'}))
    return details


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=_payload("VALIDATION_ERROR", "请求参数校验失败", request, _validation_details(exc)),
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # 原始异常只进日志：直接回给客户端会泄露连接串、文件路径与内部实现细节
    logger.exception("未处理异常：%s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=_payload("INTERNAL_ERROR", "服务内部错误", request,
                         str(exc) if settings.debug else None),
    )
