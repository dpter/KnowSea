"""服务启动后的收尾：补算历史切片质量分、恢复被中断的入库任务。

入库任务跑在进程内，服务重启（包括 --reload 触发的重启）会让执行中的任务直接消失，
数据库里却永远停在"执行中"。这里在启动时把它们重新排队，从入口重新执行；
每个任务仍由 process_document 抢占状态后才会真正运行，多实例同时启动也只会执行一次。
"""
from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging_utils import bind_log_context, reset_log_context
from app.db.base import SessionLocal
from app.db.models import Chunk, Document, IngestJob
from app.import_process.run_log import append_run_log
from app.services.chunk_quality import backfill_quality_scores
from app.services.ingest import process_document

logger = logging.getLogger("knowsea.resume")


def collect_resumable_jobs(db: Session) -> list[tuple[str, str, list[str]]]:
    """找出仍持有文档、但状态停在排队中或执行中的任务。

    返回 (任务ID, 文档ID, 需要从向量库清理的残留切片ID)。commit 由本函数负责。
    """
    started = time.perf_counter()
    rows = db.execute(
        select(IngestJob, Document).join(Document, IngestJob.document_id == Document.id)
        .where(IngestJob.status.in_(("queued", "running")), Document.active_job_id == IngestJob.id)
        .order_by(IngestJob.created_at)
    ).all()
    result: list[tuple[str, str, list[str]]] = []
    for job, document in rows:
        staged: list[str] = []
        if job.status == "running":
            # 中断那次的切片带着当次版本号且未发布，连同可能已写入的向量一起清掉
            staged = list(db.scalars(select(Chunk.id).join(Document, Chunk.document_id == Document.id).where(
                Chunk.document_id == document.id, Chunk.ingest_revision.isnot(None),
                or_(Document.active_revision.is_(None), Chunk.ingest_revision != Document.active_revision),
            )).all())
            if staged:
                db.execute(delete(Chunk).where(Chunk.id.in_(staged)))
            job.status, job.stage = "queued", "queued"
            append_run_log(job, started, "服务重启：上次执行被中断，已重新排队，将从入口重新执行", "WARNING")
            job.stage_history = [*(job.stage_history or []),
                                 {"stage": "queued", "elapsed_ms": 0, "detail": "服务重启后重新排队"}]
        result.append((job.id, document.id, staged))
    if result:
        db.commit()
    return result


def _run_queue(pending: list[tuple[str, str, list[str]]]) -> None:
    from app.integrations.vectorstores import get_vector_store

    for job_id, document_id, staged in pending:
        tokens = bind_log_context(task_id=job_id, document_id=document_id)
        try:
            if staged:
                try:
                    get_vector_store().delete_chunks(staged)
                except Exception:
                    # 残留向量对应的切片已删除，检索时会被业务库过滤掉
                    logger.warning("中断任务的残留向量清理失败：job=%s", job_id, exc_info=True)
            process_document(job_id, document_id)
        except Exception:
            logger.exception("恢复任务失败：job=%s", job_id)
        finally:
            reset_log_context(tokens)


def startup_maintenance() -> dict[str, int]:
    """启动维护：补算质量分、恢复中断任务；返回各项数量。失败只记日志，不影响启动。"""
    summary = {"rescored": 0, "resumed": 0, "stale_syncs": 0}
    pending: list[tuple[str, str, list[str]]] = []
    try:
        with SessionLocal() as db:
            summary["rescored"] = backfill_quality_scores(db)
            from app.services.connectors import close_stale_runs

            summary["stale_syncs"] = close_stale_runs(db)
            if settings.resume_jobs_on_startup:
                pending = collect_resumable_jobs(db)
    except Exception:
        logger.exception("启动维护失败，跳过质量分补算与任务恢复")
        return summary
    summary["resumed"] = len(pending)
    if summary["rescored"]:
        logger.info("已为 %d 个历史切片补算质量分", summary["rescored"])
    if pending:
        logger.info("发现 %d 个被中断的入库任务，已重新排队", len(pending))
        threading.Thread(target=_run_queue, args=(pending,), name="job-resume", daemon=True).start()
    return summary
