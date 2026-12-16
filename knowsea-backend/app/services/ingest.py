"""API 与入库图之间的任务生命周期。"""
from __future__ import annotations

import logging
import time

import httpx
from sqlalchemy import case, delete, select, update
from sqlalchemy.orm import Session

from app.core.errors import APIError, ConflictError
from app.core.logging_utils import bind_log_context, reset_log_context
from app.core.utils import new_id
from app.db.base import SessionLocal
from app.db.leases import LeaseLost, deadline, heartbeat, now, renew
from app.db.models import Chunk, Document, IngestJob
from app.db.publication import check_connector_target
from app.import_process.main_graph import ImportRun, WorkflowError, build_import_graph
from app.import_process.run_log import append_run_log, emit_run_log
from app.import_process.tracing import trace_ingest
from app.services.access import authorize_task, bind_task

logger = logging.getLogger("knowsea.ingest")


def enqueue(db: Session, document: Document, operator: str | None, job: IngestJob | None = None, *, actor=None, action='retry') -> IngestJob:
    """Reserve one job per document; commit is the caller's responsibility."""
    db.flush()
    check_connector_target(db, document)
    ident = job.id if job else new_id("job", 32)
    result = db.execute(update(Document).where(Document.id == document.id,
        Document.active_job_id.is_(None)).values(active_job_id=ident,
        status=case((Document.status == "ready", "ready"), else_="reprocessing")))
    if result.rowcount != 1:
        raise ConflictError("该文档已有处理任务", code="DOCUMENT_JOB_ACTIVE")
    if job is None:
        # SQLite 的 CURRENT_TIMESTAMP 只有秒精度，同秒重建不能按随机 ID 猜测最新任务。
        job = IngestJob(id=ident, document_id=document.id, created_at=now(), stage="queued", status="queued",
                        operator=operator, source_type=document.source_type or "upload")
        db.add(job)
    else:
        changed = db.execute(update(IngestJob).where(IngestJob.id == ident,
            IngestJob.document_id == document.id, IngestJob.status.in_(("failed", "cancelled"))).values(
                execution_id=None, lease_expires_at=None,
                attempt=IngestJob.attempt + 1, stage="queued", status="queued",
                error_code=None, error_message=None, duration_ms=0, stage_history=None, run_logs=None))
        if changed.rowcount != 1:
            raise ConflictError("只有失败或已取消的任务可以重试", code="JOB_NOT_RETRYABLE")
    bind_task(db,job.id,actor,action)
    return job


def _remove_vectors(run: ImportRun, ids: list[str]) -> None:
    if not ids:
        return
    try:
        run.store.delete_chunks(ids)
    except Exception:
        # Staged and retired IDs are also rejected by SQL during retrieval.
        logger.warning("向量清理未完成，检索将忽略未发布索引", exc_info=True)


def process_document(job_id: str, document_id: str) -> None:
    tokens = bind_log_context(task_id=job_id, document_id=document_id)
    started = time.perf_counter()
    run = None
    try:
        with SessionLocal() as db:
            doc = db.get(Document, document_id)
            if not doc or doc.active_job_id != job_id:
                return
            execution_id = new_id("rev", 32)
            claimed = db.execute(update(IngestJob).where(IngestJob.id == job_id,
                IngestJob.document_id == document_id, IngestJob.status == "queued").values(
                    status="running", stage="validating", execution_id=execution_id, lease_expires_at=deadline()))
            if claimed.rowcount != 1:
                return
            db.commit()
            job = db.get(IngestJob, job_id)
            if not job or job.execution_id != execution_id:
                return
            try:
                authorize_task(db,job.id,doc)
                run = ImportRun(db, doc, job, started)
                with heartbeat(SessionLocal, IngestJob, job_id, execution_id):
                    with trace_ingest(job_id, job.attempt, execution_id) as trace:
                        run.trace = trace
                        build_import_graph(run).invoke({})
            except Exception as exc:
                db.rollback()
                try:
                    renew(db, IngestJob, job_id, execution_id)
                except LeaseLost:
                    db.rollback()
                    # 迟到的 upsert 可能晚于回收器清理；绝不能删除已成功发布的批次。
                    published = db.scalar(select(Document.active_revision).where(Document.id == document_id))
                    db.rollback()
                    if run and published != execution_id:
                        _remove_vectors(run, run.attempted_ids)
                    return
                job.lease_expires_at = None
                if isinstance(exc, WorkflowError):
                    code, message = exc.code, str(exc)
                elif isinstance(exc, APIError):
                    code, message = exc.code, exc.message
                elif isinstance(exc, (TimeoutError, httpx.TimeoutException)):
                    code, message = f"{job.stage.upper()}_TIMEOUT", "处理超时，请稍后重试"
                else:
                    code, message = f"{job.stage.upper()}_FAILED", "处理失败，请联系管理员查看任务日志"
                    # 未知异常必须留痕，否则线上只能看到一句泛化提示，无法定位
                    logger.exception("入库任务失败：job=%s doc=%s stage=%s", job_id, document_id, job.stage)
                # Do not put presigned URLs, local paths, or provider responses in API errors.
                failure = f"处理失败：{message}（{code}）"
                if run:
                    db.execute(delete(Chunk).where(Chunk.document_id == document_id,
                                                   Chunk.ingest_revision == run.revision))
                db.execute(update(Document).where(Document.id == document_id, Document.active_job_id == job_id)
                    .values(active_job_id=None, status=case((Document.status == "ready", "ready"), else_="failed")))
                job.status, job.error_code, job.error_message = "failed", code, message
                job.duration_ms = int((time.perf_counter() - started) * 1000)
                append_run_log(job, started, failure, "ERROR")
                db.commit()
                emit_run_log(job, failure, "ERROR")
                if run:
                    _remove_vectors(run, run.attempted_ids)
            else:
                _remove_vectors(run, run.retired_ids)
    except Exception:
        logger.exception("无法写入任务状态")
    finally:
        reset_log_context(tokens)
