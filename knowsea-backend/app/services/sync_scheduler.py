"""按 UTC 到期时间登记同步。领取、推进下次时间、登记运行和执行身份在同一事务。"""
import logging
import re
import threading
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import APIError, BadRequestError, ForbiddenError
from app.core.utils import new_id
from app.db.base import SessionLocal
from app.db.leases import now
from app.db.models import Connector, SyncRun, User
from app.services import connectors
from app.services.access import bind_task, require, resolve

logger = logging.getLogger(__name__)


def next_due(stamp, minutes: int, cron: str | None):
    if not cron:
        return stamp + timedelta(minutes=minutes) if minutes else None
    if minutes or len(cron.split()) != 5 or not re.fullmatch(r"[0-9*/ ,\-]+", cron):
        raise BadRequestError("请使用五段数字 Cron（分 时 日 月 周），不能同时设置间隔")
    try:
        # 固定 UTC+8，无夏令时；库内仍使用 UTC。
        offset = timedelta(hours=8)
        return croniter(cron, stamp + offset, max_years_between_matches=8).get_next(datetime) - offset
    except (ValueError, KeyError, OverflowError) as exc:
        raise BadRequestError("Cron 无效或未来八年内无可执行时间") from exc


def _actor(db: Session, item: Connector) -> AccessScope:
    if not settings.auth_enabled and item.scheduled_by == "dev":
        return AccessScope(user_id="dev", is_admin=True)
    scope = resolve(db, db.get(User, item.scheduled_by) if item.scheduled_by else None)
    require(scope, "connectors", item.kb_id)
    if "tiers" not in scope.extra or item.security_level not in (scope.security_levels or []):
        raise ForbiddenError()
    return scope


def claim_due(db: Session, connector_id: str) -> SyncRun | None:
    item = connectors.lock_connector(db, connector_id)
    stamp = now()
    if (not item or item.status != "active" or not (item.interval_minutes or item.cron)
            or not item.next_sync_at or item.next_sync_at > stamp):
        return None
    following = next_due(stamp, item.interval_minutes or 0, item.cron)
    if connectors.running_sync(db, connector_id):
        item.next_sync_at = following
        return None  # 已有手动或定时任务在运行，不叠加、不积压补跑。
    try:
        actor = _actor(db, item)
        run = connectors.register_sync(db, item)
    except (APIError, OSError) as exc:
        item.next_sync_at = following
        reason = "同步来源不可用，请检查目录与允许范围"
        if isinstance(exc, APIError):
            if exc.status_code in (401, 403):
                reason = "定时配置人已失效或权限不足，请重新配置"
            elif exc.code in ("KB_NOT_ACTIVE", "KNOWLEDGE_BASE_NOT_FOUND"):
                reason = "目标知识库不可用"
        item.last_sync_at, item.last_sync_status = stamp, "failed"
        db.add(SyncRun(id=new_id("sync", 16), connector_id=item.id, trigger_type="scheduled",
                       status="failed", message=reason))
        return None
    item.next_sync_at = following
    run.trigger_type = "scheduled"
    bind_task(db, run.id, actor, "connectors")
    return run


def dispatch_due(stop: threading.Event) -> None:
    with SessionLocal() as db:
        ids = db.scalars(select(Connector.id).where(
            Connector.status == "active", or_(Connector.interval_minutes > 0, Connector.cron.is_not(None)), Connector.next_sync_at <= now(),
        ).order_by(Connector.next_sync_at, Connector.id).limit(10)).all()
    for connector_id in ids:
        if stop.is_set():
            break
        try:
            with SessionLocal.begin() as db:
                run = claim_due(db, connector_id)
            if run:
                connectors.launch_sync(run)
        except Exception:
            logger.exception("定时同步登记失败：%s", connector_id)


def run_scheduler(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            dispatch_due(stop)
        except Exception:
            logger.exception("读取定时同步计划失败")
        stop.wait(15)
