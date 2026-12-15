"""全局观测独立授权；仅返回汇总指标和告警处理记录。"""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import permission
from app.core.auth import AccessScope
from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.db.base import get_db
from app.db.leases import now
from app.db.models import AlertDelivery, AlertIncident, AlertRule
from app.services.access import event
from app.services.monitoring import METRICS, probes, sample, send

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


class RuleUpdate(BaseModel):
    threshold: int = Field(ge=1, le=10000000, strict=True)
    enabled: bool


def _incident(item: AlertIncident) -> dict:
    return dict(id=item.id, metric=item.metric, threshold=item.threshold, peak=item.peak,
                opened_at=item.opened_at, closed_at=item.closed_at, close_reason=item.close_reason,
                acknowledged_by=item.acknowledged_by, acknowledged_at=item.acknowledged_at)


@router.get("", summary="指标快照、当前告警和历史记录")
def dashboard(page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=100),
              db: Session = Depends(get_db), scope: AccessScope = Depends(permission("monitor"))):
    rules = {row.metric: row for row in db.scalars(select(AlertRule))}
    metrics = []
    for key, (label, unit, _) in METRICS.items():
        if rule := rules.get(key):
            metrics.append(dict(metric=key, label=label, unit=unit, enabled=rule.enabled,
                                threshold=rule.threshold, value=rule.last_value, checked_at=rule.checked_at))
    active = db.scalars(select(AlertIncident).where(AlertIncident.closed_at.is_(None))
                        .order_by(AlertIncident.opened_at.desc())).all()
    closed = AlertIncident.closed_at.is_not(None)
    total = db.scalar(select(func.count(AlertIncident.id)).where(closed))
    history = db.scalars(select(AlertIncident).where(closed).order_by(AlertIncident.closed_at.desc(), AlertIncident.id)
                         .offset((page - 1) * size).limit(size)).all()
    deliveries = dict(db.execute(select(AlertDelivery.status, func.count()).group_by(AlertDelivery.status)).all())
    return dict(webhook=bool(settings.alert_webhook_url), deliveries=deliveries, metrics=metrics, active=list(map(_incident, active)), history=list(map(_incident, history)), total=total)


@router.post("/sample", summary="立即采集全局指标")
def check_now(db: Session = Depends(get_db), scope: AccessScope = Depends(permission("monitor"))):
    db.commit()
    if not sample(db, force=True):
        raise ConflictError("监控规则尚未初始化")
    db.commit()
    return {"sampled": True}


@router.put("/rules/{metric}", summary="修改告警阈值与开关并立即重新判定")
def update_rule(metric: str, body: RuleUpdate, db: Session = Depends(get_db),
                scope: AccessScope = Depends(permission("monitor"))):
    if metric not in METRICS:
        raise NotFoundError("metric", metric)
    unit = METRICS[metric][1]
    if (unit == '%' and body.threshold > 100) or (unit == '次' and body.threshold != 1):
        raise BadRequestError('百分比上限为 100，连接异常阈值固定为 1')
    db.commit()
    measurements = probes()
    # 按采样器相同的顺序加锁，避免更新规则与后台采集交叉覆盖。
    db.execute(update(AlertRule).where(AlertRule.metric == "ingest_failed").values(checked_at=now()))
    result = db.execute(update(AlertRule).where(AlertRule.metric == metric).values(**body.model_dump()))
    if result.rowcount != 1:
        raise NotFoundError("metric", metric)
    event(db, scope.user_id, "alert.configure", metric, **body.model_dump())
    sample(db, force=True, measurements=measurements)
    db.commit()
    return {"metric": metric}


@router.post("/alerts/{incident_id}/ack", summary="确认已关注告警，不抑制后续采集")
def acknowledge(incident_id: str, db: Session = Depends(get_db),
                scope: AccessScope = Depends(permission("monitor"))):
    result = db.execute(update(AlertIncident).where(
        AlertIncident.id == incident_id, AlertIncident.closed_at.is_(None),
        AlertIncident.acknowledged_at.is_(None),
    ).values(acknowledged_at=now(), acknowledged_by=scope.username or scope.user_id))
    if result.rowcount != 1:
        raise ConflictError("该告警已确认、已关闭或不存在，请刷新")
    event(db, scope.user_id, "alert.acknowledge", incident_id)
    db.commit()
    return {"acknowledged": True}


@router.post('/notify-test')
def notify_test(db: Session = Depends(get_db), scope=Depends(permission('monitor'))):
    from app.core.utils import new_id
    if not settings.alert_webhook_url:
        raise ConflictError('未配置外部通知地址')
    ident = new_id('test')
    db.commit()
    ok = send(dict(id=ident, phase='test', at=now().isoformat() + 'Z'))
    event(db, scope.user_id, 'alert.test', ident, ok=ok)
    db.commit()
    return {'ok': ok}
