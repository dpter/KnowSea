"""存储显式的入库事件，不采集第三方日志、异常正文或文档内容。"""
from __future__ import annotations

import logging
import time
from typing import Literal

from app.core.logging_utils import bind_log_context, reset_log_context
from app.db.models import IngestJob

LogLevel = Literal["INFO", "WARNING", "ERROR"]
_MAX_EVENTS = 80
logger = logging.getLogger("knowsea.ingest")


def append_run_log(job: IngestJob, started: float, message: str, level: LogLevel = "INFO") -> None:
    """Append an internal safe message; callers own the transaction boundary."""
    event: dict[str, str | int] = {
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "stage": job.stage,
        "level": level,
        "message": message,
    }
    job.run_logs = [*(job.run_logs or []), event][-_MAX_EVENTS:]


def emit_run_log(job: IngestJob, message: str, level: LogLevel = "INFO") -> None:
    context = bind_log_context(task_id=job.id, document_id=job.document_id, stage=job.stage)
    try:
        logger.log(getattr(logging, level), "%s", message)
    finally:
        reset_log_context(context)
