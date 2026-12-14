"""由数据库持久化的评测队列；每个 API 进程串行消费。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from threading import Event
from time import monotonic

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import BadRequestError
from app.core.utils import new_id
from app.db.base import SessionLocal
from app.db.models import EvaluationCase, EvaluationRun, EvaluationSet, User
from app.services import retrieval_config
from app.services.access import eval_allowed, resolve
from app.services.evaluation import evaluate_cases

logger = logging.getLogger("knowsea.evaluation_jobs")
POLL_SECONDS = 2
# 单题可能涉及多个串行模型与降级调用。按题续租，避免另一实例回收活跃任务。
CASE_LEASE = timedelta(hours=1)


class EvaluationStopped(Exception):
    """任务已不可继续；消息可安全展示给管理员。"""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _case_count(db: Session, set_id: str) -> int:
    return db.scalar(select(func.count()).select_from(EvaluationCase).where(EvaluationCase.set_id == set_id)) or 0


def enqueue_evaluation(db: Session, eval_set: EvaluationSet, config: dict, requested_by: str) -> EvaluationRun:
    count = _case_count(db, eval_set.id)
    if not count:
        raise BadRequestError("该评测集还没有题目，请先添加", "EVALUATION_SET_EMPTY")
    # 在入队时冻结全部检索参数。跨库评测不借用某一个库的覆盖值。
    kb_ids = eval_set.kb_ids or []
    effective = retrieval_config.resolve(kb_ids[0] if len(kb_ids) == 1 else None, db,
                                         depth=config.get("depth"), overrides=config)
    snapshot = {key: effective[key] for key in ("depth", *retrieval_config.SEARCH_FIELDS)}
    snapshot["evaluation_mode"] = config.get("evaluation_mode", "end_to_end")
    run = EvaluationRun(
        id=new_id("run"), set_id=eval_set.id, requested_by=requested_by,
        config_snapshot=snapshot, status="queued", case_count=count, completed_cases=0,
    )
    db.add(run)
    db.flush()
    db.refresh(run)
    db.commit()
    return run


def _expire_interrupted() -> None:
    with SessionLocal.begin() as db:
        now = _utc_now()
        # 服务进程崩溃时保留已记录的进度，不从头重跑并重复计费。
        db.execute(update(EvaluationRun).where(
            EvaluationRun.status == "running",
            or_(EvaluationRun.lease_expires_at.is_(None), EvaluationRun.lease_expires_at <= now),
        ).values(status="failed", error_message="评测执行中断，请重新提交", lease_expires_at=None))


def _claim_next() -> str | None:
    with SessionLocal() as db:
        run_id = db.scalar(select(EvaluationRun.id).where(EvaluationRun.status == "queued")
                           .order_by(EvaluationRun.created_at, EvaluationRun.id).limit(1))
        claimed = None
        if run_id:
            result = db.execute(update(EvaluationRun).where(
                EvaluationRun.id == run_id, EvaluationRun.status == "queued",
            ).values(status="running", lease_expires_at=_utc_now() + CASE_LEASE))
            if result.rowcount == 1:
                claimed = run_id
        db.commit()
        return claimed


def _update_running(run_id: str, **values) -> bool:
    with SessionLocal() as db:
        result = db.execute(update(EvaluationRun).where(
            EvaluationRun.id == run_id, EvaluationRun.status == "running",
        ).values(**values))
        db.commit()
        return result.rowcount == 1


def _execute(run_id: str, stop: Event) -> None:
    def progress(completed: int, **values) -> None:
        if stop.is_set():
            if completed:
                _update_running(run_id, completed_cases=completed)
            raise EvaluationStopped("评测执行中断，请重新提交")
        if not _update_running(run_id, completed_cases=completed, lease_expires_at=_utc_now() + CASE_LEASE, **values):
            raise EvaluationStopped("评测任务已结束")

    try:
        with SessionLocal() as db:
            run = db.get(EvaluationRun, run_id)
            if run is None or run.status != "running":
                return
            if settings.auth_enabled:
                user = db.get(User, run.requested_by) if run.requested_by else None
                if user is None or not user.is_active:
                    raise EvaluationStopped("提交者已没有运行评测的权限")
                access = resolve(db,user)
            else:
                access = AccessScope(user_id="dev", username="dev", role="admin", is_admin=True)
            eval_set = db.get(EvaluationSet, run.set_id)
            if eval_set is None:
                raise EvaluationStopped("评测集已被删除")
            cases = list(db.scalars(select(EvaluationCase).where(EvaluationCase.set_id == run.set_id)
                                    .order_by(EvaluationCase.created_at, EvaluationCase.id)))
            if not cases:
                raise EvaluationStopped("评测集没有可用题目")
            kb_ids = list(eval_set.kb_ids or [])
            if not eval_allowed(access,kb_ids):
                raise EvaluationStopped('提交者已没有运行评测的权限')
            config = {**(run.config_snapshot or {}), "set_version": eval_set.version, "kb_ids": kb_ids}
            # 此后不再用加载评测题目的数据库会话。
        progress(0, case_count=len(cases))
        result = evaluate_cases(cases, kb_ids, config, access, SessionLocal, progress)
        # 旧库分数列 NOT NULL。仅在落库边界填兼容值；读时以快照的样本数为准。
        for key in result.get("config_snapshot", {}).get("metric_stats", {}):
            if result[key] is None:
                result[key] = 0.0
        _update_running(run_id, **result, status="completed", lease_expires_at=None)
    except EvaluationStopped as exc:
        _update_running(run_id, status="failed", error_message=str(exc), lease_expires_at=None)
    except Exception:
        logger.exception("评测运行失败：run_id=%s", run_id)
        _update_running(run_id, status="failed", error_message="评测运行失败，请查看服务日志", lease_expires_at=None)


def run_worker(stop: Event) -> None:
    next_expiry_check = 0.0
    while not stop.is_set():
        try:
            if monotonic() >= next_expiry_check:
                _expire_interrupted()
                next_expiry_check = monotonic() + 60
            run_id = _claim_next()
            if run_id:
                _execute(run_id, stop)
                continue
        except Exception:
            logger.exception("评测队列处理失败")
        stop.wait(POLL_SECONDS)
