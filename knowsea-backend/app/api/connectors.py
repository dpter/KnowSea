"""数据连接器与同步任务接口：目前支持本地目录来源。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import permission
from app.core.auth import AccessScope
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.utils import new_id
from app.db.base import get_db
from app.db.leases import now
from app.db.models import Connector, KnowledgeBase, SyncRun
from app.services import connectors
from app.services.sync_scheduler import next_due
from app.services.access import LEVELS, bind_task, event, limited, require

router = APIRouter(prefix="/connectors", tags=["connectors"])


class ConnectorCreate(BaseModel):
    cron: str | None = Field(default=None, max_length=128)
    interval_minutes: int = Field(default=0, ge=0, le=10080, strict=True)
    name: str = Field(min_length=1, max_length=128)
    kb_id: str
    path: str = Field(min_length=1, max_length=512, description="服务器上的目录路径")
    recursive: bool = True
    security_level: str = Field(default="内部", max_length=32)
    department: Optional[str] = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list, max_length=20)


class ConnectorUpdate(BaseModel):
    cron: str | None = Field(default=None, max_length=128)
    interval_minutes: int | None = Field(default=None, ge=0, le=10080, strict=True)
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    status: Optional[str] = Field(default=None, pattern="^(active|paused)$")
    recursive: Optional[bool] = None
    path: Optional[str] = Field(default=None, min_length=1, max_length=512)


def _schedule(db: Session, item: Connector, scope: AccessScope, minutes: int, cron: str | None = None):
    cron = (cron or "").strip() or None
    due = next_due(now(), minutes, cron)
    if due and scope.security_levels is not None and item.security_level not in scope.security_levels:
        raise ForbiddenError("没有此密级的同步权限")
    item.interval_minutes = minutes
    item.cron = cron
    item.scheduled_by = scope.user_id if due else None
    item.next_sync_at = due if item.status == "active" else None
    event(db, scope.user_id, "connector.schedule", item.id, interval_minutes=minutes, cron=cron, status=item.status)


def _serialize(db: Session, item: Connector, kb_names: dict[str, str]) -> dict:
    return {
        "id": item.id, "name": item.name, "kind": item.kind, "kb_id": item.kb_id,
        "kb_name": kb_names.get(item.kb_id, item.kb_id), "path": item.path,
        "recursive": bool(item.recursive), "status": item.status,
        "security_level": item.security_level, "department": item.department, "tags": item.tags or [],
        "document_count": connectors.document_count(db, item),
        "cron": item.cron, "interval_minutes": item.interval_minutes or 0, "next_sync_at": item.next_sync_at,
        "last_sync_at": item.last_sync_at, "last_sync_status": item.last_sync_status,
        "created_by": item.created_by, "created_at": item.created_at,
    }


def _run_out(run: SyncRun) -> dict:
    return {
        "trigger_type": run.trigger_type or "manual",
        "id": run.id, "connector_id": run.connector_id, "status": run.status,
        "scanned": run.scanned, "created": run.created, "updated": run.updated,
        "unchanged": run.unchanged, "duplicates": run.duplicates, "rejected": run.rejected,
        "message": run.message, "duration_ms": run.duration_ms, "created_at": run.created_at,
    }


@router.get("", summary="连接器列表")
def list_connectors(db: Session = Depends(get_db), scope: AccessScope = Depends(permission('connectors'))):
    kb_names = {kb.id: kb.name for kb in db.query(KnowledgeBase).all()}
    items = db.query(Connector).order_by(Connector.created_at.desc()).all()
    if not scope.is_admin:
        items = [c for c in items if c.kb_id in set(limited(scope,'connectors').kb_ids or [])]
    return [_serialize(db, c, kb_names) for c in items]


@router.get("/sync-stats", summary="同步统计")
def sync_stats(db: Session = Depends(get_db), scope: AccessScope = Depends(permission('connectors'))):
    return connectors.connector_stats(db, limited(scope,'connectors').kb_ids)


@router.get("/sync-runs", summary="最近的同步记录")
def list_sync_runs(
    connector_id: Optional[str] = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    query = db.query(SyncRun).join(Connector, SyncRun.connector_id == Connector.id)
    if connector_id:
        query = query.filter(SyncRun.connector_id == connector_id)
    if not scope.is_admin:
        query = query.filter(Connector.kb_id.in_(limited(scope,'connectors').kb_ids or []))
    rows = query.order_by(SyncRun.created_at.desc()).limit(min(max(limit, 1), 200)).all()
    names = {c.id: c.name for c in db.query(Connector).all()}
    return [{**_run_out(r), "connector_name": names.get(r.connector_id, r.connector_id)} for r in rows]


@router.post("", status_code=201, summary="新建连接器")
def create_connector(
    payload: ConnectorCreate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    require(scope,'connectors',payload.kb_id)
    if payload.security_level not in LEVELS or (scope.security_levels is not None and payload.security_level not in scope.security_levels):
        raise ForbiddenError()
    from app.services.publications import managed
    db.get(KnowledgeBase, payload.kb_id, with_for_update=True, populate_existing=True)
    connectors.ensure_knowledge_base(db, payload.kb_id)
    if managed(db, payload.kb_id, lock=True):
        raise ConflictError('受控知识域请通过文件上传和审核发布，不支持连接器直接同步')
    connectors.resolve_path(payload.path)
    item = Connector(
        id=new_id("conn", 16), name=payload.name.strip(), kind="local_dir", kb_id=payload.kb_id,
        path=payload.path.strip(), recursive=payload.recursive, status="active",
        security_level=payload.security_level, department=payload.department,
        tags=[t.strip() for t in payload.tags if t.strip()], created_by=scope.username or scope.user_id,
    )
    if payload.interval_minutes or payload.cron:
        _schedule(db, item, scope, payload.interval_minutes, payload.cron)
    db.add(item)
    db.commit()
    db.refresh(item)
    kb_names = {kb.id: kb.name for kb in db.query(KnowledgeBase).all()}
    return _serialize(db, item, kb_names)


@router.patch("/{connector_id}", summary="修改连接器（改名、启停、调整范围）")
def update_connector(
    connector_id: str,
    payload: ConnectorUpdate,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    item = connectors.lock_connector(db, connector_id)
    if not item:
        raise NotFoundError("connector", connector_id)
    require(scope,'connectors',item.kb_id)
    source_changed = ((payload.path is not None and payload.path.strip() != item.path)
                      or (payload.recursive is not None and payload.recursive != item.recursive))
    if source_changed and connectors.running_sync(db, connector_id):
        raise ConflictError("同步期间不能修改来源范围", code="SYNC_RUNNING")
    if payload.path is not None and payload.path.strip() != item.path:
        connectors.resolve_path(payload.path)
        item.path = payload.path.strip()
    if payload.name is not None:
        item.name = payload.name.strip()
    if payload.status is not None:
        item.status = payload.status
    if payload.recursive is not None:
        item.recursive = payload.recursive
    minutes = item.interval_minutes or 0
    if payload.interval_minutes is not None or "cron" in payload.model_fields_set:
        _schedule(db, item, scope, payload.interval_minutes or 0, payload.cron)
    elif payload.status == "paused":
        item.next_sync_at = None
    elif (minutes or item.cron) and (source_changed or payload.status == "active"):
        _schedule(db, item, scope, minutes, item.cron)
    db.commit()
    db.refresh(item)
    kb_names = {kb.id: kb.name for kb in db.query(KnowledgeBase).all()}
    return _serialize(db, item, kb_names)


@router.delete("/{connector_id}", summary="删除连接器配置（不删除已同步的文档）")
def delete_connector(
    connector_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    item = connectors.lock_connector(db, connector_id)
    if not item:
        raise NotFoundError("connector", connector_id)
    require(scope,'connectors',item.kb_id)
    if connectors.running_sync(db, connector_id):
        raise ConflictError("连接器正在同步中，暂时不能删除", code="SYNC_RUNNING")
    db.query(Connector).filter(Connector.id == connector_id).delete()
    db.commit()
    return {"deleted": connector_id}


@router.post("/{connector_id}/sync", status_code=202, summary="立即同步")
def sync_connector(
    connector_id: str,
    retry_of: str | None = None,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    item = db.get(Connector, connector_id)
    if not item:
        raise NotFoundError("connector", connector_id)
    require(scope,'connectors',item.kb_id)
    if scope.security_levels is not None and item.security_level not in scope.security_levels:
        raise ForbiddenError("没有此密级的同步权限")
    if retry_of:
        original = db.get(SyncRun, retry_of)
        if not original or original.connector_id != item.id or original.status != "failed":
            raise ConflictError("仅可重试该连接器的失败任务")
    run = connectors.start_sync(db, item)
    if retry_of:
        run.trigger_type = "retry"
        event(db, scope.user_id, "connector.retry", run.id, retry_of=retry_of)
    bind_task(db,run.id,scope,'connectors')
    db.commit()
    db.refresh(run)
    connectors.launch_sync(run)  # 提交之后再启动线程，线程才能读到这条同步记录
    return _run_out(run)


@router.get("/{connector_id}/syncs", summary="某个连接器的同步记录")
def list_runs_of(
    connector_id: str,
    db: Session = Depends(get_db),
    scope: AccessScope = Depends(permission('connectors')),
):
    item = db.get(Connector, connector_id)
    if not item:
        raise NotFoundError("connector", connector_id)
    require(scope,'connectors',item.kb_id)
    # 同步记录会暴露源端目录路径与文件名，必须按连接器所属知识库校验可见范围
    if not scope.is_admin and scope.kb_ids is not None and item.kb_id not in set(scope.kb_ids):
        raise ForbiddenError(f"无权访问知识库：{item.kb_id}")
    runs = db.query(SyncRun).filter(SyncRun.connector_id == connector_id) \
        .order_by(SyncRun.created_at.desc()).limit(50).all()
    return [_run_out(r) for r in runs]
