"""按数据库时间窗口监控汇总指标，不采集正文、路径和模型凭据。"""
import logging
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx
import psutil

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.utils import new_id
from app.db.base import SessionLocal
from app.db.leases import now
from app.db.models import AlertDelivery, AlertIncident, AlertRule, ChatMessage, Chunk, Document, IngestJob, SyncRun
from app.services.access import published_document

logger = logging.getLogger(__name__)
# 指标名称、单位、默认阈值。时间字段统一为无时区 UTC。
METRICS = {
    "ingest_failed": ("近 1 小时新增失败入库任务", "个", 3),
    "sync_failed": ("近 1 小时新增失败同步任务", "个", 1),
    "queued": ("当前排队入库任务", "个", 20),
    "vector_failed": ("当前有效版本向量失败", "片", 1),
    "latency": ("近 1 小时平均问答时延", "ms", 10000),
    "cpu": ("CPU 使用率", "%", 95),
    "memory": ("内存使用率", "%", 95),
    "disk": ("服务工作目录所在磁盘使用率", "%", 95),
    "database": ("业务数据库探测耗时", "ms", 1000),
    "milvus": ("Milvus 连接异常", "次", 1),
    "model": ("模型服务健康检查异常", "次", 1),
}


def ensure_rules(db: Session) -> None:
    for key, (_, _, threshold) in METRICS.items():
        if db.get(AlertRule, key) is None:
            try:
                with db.begin_nested():
                    db.add(AlertRule(metric=key, threshold=threshold))
                    db.flush()
            except IntegrityError:  # 同时启动的另一进程已创建
                if db.get(AlertRule, key, with_for_update=True) is None:
                    raise


def probes():
    def milvus():
        from app.integrations.vectorstores import get_vector_store
        get_vector_store()._connect(timeout=3).list_collections(timeout=3)
        return 0

    def model():
        with httpx.stream('GET', settings.monitor_model_url, timeout=3, follow_redirects=False) as response:
            return int(not response.is_success)

    values = dict(milvus=None, model=None)
    checks = dict(cpu=lambda: psutil.cpu_percent(interval=0.1), memory=lambda: psutil.virtual_memory().percent,
                  disk=lambda: psutil.disk_usage(str(Path.cwd())).percent)
    if settings.vector_store == 'milvus':
        checks['milvus'] = milvus
    if settings.monitor_model_url:
        checks['model'] = model
    for key, check in checks.items():
        try:
            values[key] = check()
        except Exception:
            values[key] = 1 if key in ('milvus', 'model') else None
    return values


def _notify(db, incident, phase, stamp):
    if settings.alert_webhook_url:
        db.add(AlertDelivery(id=f'{incident.id}:{phase}', incident_id=incident.id, phase=phase, due_at=stamp))


def send(payload):
    # URL 只来自服务端配置；不记录异常正文、响应或 URL。
    try:
        with httpx.stream('POST', settings.alert_webhook_url, json=payload, timeout=4,
                          follow_redirects=False, headers={'Idempotency-Key': payload['id']}) as resp:
            return resp.is_success
    except Exception:
        return False


def deliver(sessions, stop=None):
    if not settings.alert_webhook_url:
        return
    due = (AlertDelivery.status.in_(['pending', 'sending']), AlertDelivery.due_at <= now())
    with sessions() as db:
        ids = db.scalars(select(AlertDelivery.id).where(*due).order_by(AlertDelivery.due_at).limit(20)).all()
    for ident in ids:
        if stop and stop.is_set():
            break
        with sessions.begin() as db:
            # 条件领取；进程退出后其他 worker 可在租约到期后接管。
            if not db.execute(update(AlertDelivery).where(AlertDelivery.id == ident, *due).values(
                    due_at=now() + timedelta(seconds=60), status='sending', attempts=AlertDelivery.attempts + 1)).rowcount:
                continue
            row = db.get(AlertDelivery, ident)
            incident = db.get(AlertIncident, row.incident_id)
            if row.phase == 'recovered':
                opening = db.get(AlertDelivery, row.incident_id + ':opened')
                if opening and opening.status in ('pending', 'sending'):
                    row.status, row.due_at = 'pending', opening.due_at + timedelta(seconds=1)
                    row.attempts -= 1
                    continue
            attempt = row.attempts
            stamp = incident.opened_at if row.phase == 'opened' else incident.closed_at
            payload = dict(id=ident, incident_id=incident.id, phase=row.phase, metric=incident.metric,
                           threshold=incident.threshold, peak=incident.peak, at=stamp.isoformat() + 'Z')
        success = send(payload)
        with sessions.begin() as db:
            db.execute(update(AlertDelivery).filter_by(id=ident, status='sending', attempts=attempt).values(
                status='sent' if success else 'failed' if attempt >= 5 else 'pending',
                due_at=now() + timedelta(seconds=30 * 2 ** min(attempt - 1, 4))))


def _measure(db: Session, stamp) -> dict[str, float | None]:
    since = stamp - timedelta(hours=1)

    def failures(model):
        return db.scalar(select(func.count(model.id)).where(
            model.status == "failed", model.created_at >= since, model.created_at <= stamp))

    latency = db.scalar(select(func.avg(ChatMessage.latency_ms)).where(
        ChatMessage.role == "assistant", ChatMessage.latency_ms > 0,
        ChatMessage.created_at >= since, ChatMessage.created_at <= stamp))
    return {
        "ingest_failed": failures(IngestJob), "sync_failed": failures(SyncRun),
        "queued": db.scalar(select(func.count(IngestJob.id)).where(IngestJob.status == "queued")),
        "vector_failed": db.scalar(select(func.count(Chunk.id)).join(Document).where(
            published_document(), Chunk.kb_id == Document.kb_id, Chunk.vector_status == "failed",
            Chunk.ingest_revision.is_not_distinct_from(Document.active_revision))),
        "latency": round(float(latency), 2) if latency is not None else None,
    }


def _record(db: Session, rule: AlertRule, value: float | None, stamp) -> None:
    rule.checked_at, rule.last_value = stamp, value
    active = db.get(AlertIncident, rule.incident_id, with_for_update=True) if rule.incident_id else None
    if rule.enabled and value is not None and value >= rule.threshold:
        if not active:
            active = AlertIncident(id=new_id("alert", 16), metric=rule.metric, opened_at=stamp,
                                   threshold=rule.threshold, peak=value)
            rule.incident_id = active.id
            db.add(active)
            _notify(db, active, "opened", stamp)
        else:
            active.peak = max(active.peak, value)
    elif active:
        active.closed_at = stamp
        active.close_reason = "disabled" if not rule.enabled else "no_data" if value is None else "recovered"
        if active.close_reason == "recovered":
            _notify(db, active, "recovered", stamp)
        rule.incident_id = None


def sample(db: Session, *, force: bool = False, measurements=None) -> bool:
    values = dict(measurements) if measurements is not None else probes()
    start = time.perf_counter()
    db.scalar(select(1))
    values['database'] = round((time.perf_counter() - start) * 1000, 2)
    # 先用固定的规则行取得写锁，事务内完成采样、告警创建/恢复、快照更新。
    # 多个服务进程并行轮询也只会产生一条活动告警。SQLite 也支持条件 UPDATE。
    stamp = now()
    gate = update(AlertRule).where(AlertRule.metric == "ingest_failed")
    if not force:
        gate = gate.where(or_(AlertRule.checked_at.is_(None), AlertRule.checked_at <= stamp - timedelta(seconds=30)))
    if not db.execute(gate.values(checked_at=stamp).execution_options(synchronize_session=False)).rowcount:
        return False
    rules = db.scalars(select(AlertRule).where(AlertRule.metric.in_(METRICS)).order_by(AlertRule.metric)
                       .with_for_update().execution_options(populate_existing=True)).all()
    values.update(_measure(db, stamp))
    for rule in rules:
        _record(db, rule, values.get(rule.metric), stamp)
    db.flush()
    return True


class DatabaseWatch:
    """数据库不可用时无法使用规则表或发件箱；每个采样进程独立跟踪。"""
    def __init__(self):
        self.incident = None
        self.sent = False

    def update(self, available):
        if not settings.alert_webhook_url:
            return
        if available and not self.sent:
            self.incident = None
            return
        if not available and self.sent:
            return
        self.incident = self.incident or new_id('db', 16)
        phase = 'recovered' if available else 'opened'
        if send(dict(id=f'{self.incident}:{phase}', incident_id=self.incident, metric='database_unavailable',
                     phase=phase, at=now().isoformat() + 'Z')):
            self.sent = not available
            if available:
                self.incident = None


def run_monitor(stop: threading.Event) -> None:
    watch = DatabaseWatch()
    while not stop.is_set():
        try:
            with SessionLocal.begin() as db:
                sample(db)
        except (OperationalError, InterfaceError, PoolTimeout):
            logger.error('业务数据库探测或监控事务失败')
            watch.update(False)
        except Exception:
            logger.exception('系统指标采集失败')
        else:
            watch.update(True)
            try:
                deliver(SessionLocal, stop)
            except Exception:
                logger.exception('告警投递状态更新失败')
        stop.wait(30)
