"""统一日志配置与上下文注入。

借鉴 dataset_rag 的 loguru 实践，但保留 KnowSea 的标准 logging：
  - 控制台 + 文件双输出，文件按天轮转并保留固定天数
  - request_id / task_id / document_id / stage 通过 ContextVar 自动进入每条日志
  - safe_str 转义花括号，避免异常消息触发日志框架二次格式化
"""

from __future__ import annotations

import logging
import re
import sys
from contextvars import ContextVar, Token
from logging.handlers import TimedRotatingFileHandler
from typing import Any

from app.core.config import settings

REQUEST_ID: ContextVar[str] = ContextVar("knowsea_request_id", default="-")
TASK_ID: ContextVar[str] = ContextVar("knowsea_task_id", default="-")
DOCUMENT_ID: ContextVar[str] = ContextVar("knowsea_document_id", default="-")
STAGE: ContextVar[str] = ContextVar("knowsea_stage", default="-")

_CONTEXT_VARS: dict[str, ContextVar[str]] = {
    "request_id": REQUEST_ID,
    "task_id": TASK_ID,
    "document_id": DOCUMENT_ID,
    "stage": STAGE,
}

LOG_FORMAT = (
    "%(asctime)s.%(msecs)03d | %(levelname)-8s | "
    "req=%(request_id)s job=%(task_id)s doc=%(document_id)s stage=%(stage)s | "
    "%(module)s:%(funcName)s:%(lineno)d - %(message)s"
)


class ContextFilter(logging.Filter):
    """把当前上下文变量写入 LogRecord，供 Formatter 使用。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = REQUEST_ID.get()
        record.task_id = TASK_ID.get()
        record.document_id = DOCUMENT_ID.get()
        record.stage = STAGE.get()
        return True


def _retention_days(value: str, fallback: int = 7) -> int:
    """从 '7 days' 这类配置中解析天数。"""
    match = re.search(r"\d+", value or "")
    return int(match.group()) if match else fallback


def configure_logging() -> None:
    """初始化根日志；重复调用安全，适合 uvicorn reload。"""
    root = logging.getLogger()
    if getattr(root, "_knowsea_logging_configured", False):
        return

    # 根级别放开，实际级别由 console/file handler 各自控制
    root.setLevel(logging.DEBUG)
    # HTTPX INFO includes the full request URL (including signed query strings).
    # HTTPCore DEBUG can also include storage response headers.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    for handler in list(root.handlers):
        root.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
    context_filter = ContextFilter()

    if settings.log_console_enable:
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(getattr(logging, settings.log_console_level.upper(), logging.INFO))
        console.setFormatter(formatter)
        console.addFilter(context_filter)
        root.addHandler(console)

    if settings.log_file_enable:
        log_dir = settings.log_dir_path
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_dir / "app.log",
            when="midnight",
            interval=1,
            backupCount=_retention_days(settings.log_file_retention, settings.log_retention_days),
            encoding="utf-8",
        )
        file_handler.setLevel(getattr(logging, settings.log_file_level.upper(), logging.INFO))
        file_handler.setFormatter(formatter)
        file_handler.addFilter(context_filter)
        root.addHandler(file_handler)

    root._knowsea_logging_configured = True  # type: ignore[attr-defined]


def bind_log_context(**values: Any) -> dict[str, Token[str]]:
    """绑定日志上下文，返回用于恢复的 token。"""
    tokens: dict[str, Token[str]] = {}
    for key, value in values.items():
        var = _CONTEXT_VARS.get(key)
        if var is not None and value is not None:
            tokens[key] = var.set(str(value))
    return tokens


def reset_log_context(tokens: dict[str, Token[str]]) -> None:
    """恢复 bind_log_context 之前的上下文。"""
    for key, token in tokens.items():
        var = _CONTEXT_VARS.get(key)
        if var is not None:
            var.reset(token)


def safe_str(exc: BaseException | str) -> str:
    """异常转日志字符串，转义花括号避免二次格式化报错。"""
    return str(exc).replace("{", "{{").replace("}", "}}")
