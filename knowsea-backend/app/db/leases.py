"""每次领取生成独立批次；条件更新既续租，也在写事务内锁住任务行。"""
import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import IndexRun, IngestJob, SyncRun

logger = logging.getLogger(__name__)
LEASE_SECONDS = 120


class LeaseLost(Exception):
    pass


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def deadline() -> datetime:
    return now() + timedelta(seconds=LEASE_SECONDS)


def renew(db: Session, model: type[IngestJob] | type[SyncRun] | type[IndexRun], ident: str, execution_id: str) -> None:
    with db.no_autoflush:
        changed = db.execute(update(model).where(
            model.id == ident, model.status == 'running', model.execution_id == execution_id,
            model.lease_expires_at > now(),
        ).values(lease_expires_at=deadline()).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise LeaseLost(ident)


@contextmanager
def heartbeat(sessions: sessionmaker, model: type[IngestJob] | type[SyncRun] | type[IndexRun], ident: str, execution_id: str):
    """外部服务可能比租期慢；绝不跨线程共享工作会话。"""
    stop = threading.Event()

    def beat():
        while not stop.wait(LEASE_SECONDS / 3):
            try:
                with sessions.begin() as db:
                    renew(db, model, ident, execution_id)
            except LeaseLost:
                return
            except Exception:
                logger.exception('任务续租失败，后续写入仍需校验租约：%s', ident)

    thread = threading.Thread(target=beat, name=f'lease-{ident}', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)
