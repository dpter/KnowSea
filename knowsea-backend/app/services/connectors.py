"""本地目录连接器：扫描目录里的受支持文件，登记为 connector 来源文档并入库。

与手动上传共用同一套受管原件、去重和入库流程，区别只在来源：
  - 文档 source_type = "connector"，original path 记录在 origin_uri，用来识别"同一个文件"；
  - 文件内容变化（哈希不同）时，旧版继续服务，直到新版通过索引校验并完成发布；
  - 目录里已删除的文件不会自动下线（避免误删知识），需要时在文档管理里手动停用。
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from pathlib import Path

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import BASE_DIR, settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.utils import new_id
from app.db.base import SessionLocal
from app.db.leases import LeaseLost, deadline, heartbeat, now, renew
from app.db.models import Connector, ConnectorSource, Document, KnowledgeBase, SyncRun
from app.db.publication import connector_source_id
from app.import_process.source import BUFFER_SIZE, stage_upload, supported_suffixes
from app.services.access import authorize_task
from app.services.ingest import enqueue, process_document

logger = logging.getLogger("knowsea.connector")


def resolve_path(raw: str) -> Path:
    """校验并解析来源目录：必须存在且是目录；配置了允许的根目录时必须位于其中。"""
    path = Path(raw.strip().strip('"'))
    path = (path if path.is_absolute() else BASE_DIR / path).resolve()
    if not path.is_dir():
        raise BadRequestError("目录不存在或不是文件夹", code="CONNECTOR_PATH_INVALID")
    roots = [r.strip() for r in settings.connector_allowed_roots.split(",") if r.strip()]
    if roots and not any(path.is_relative_to(Path(r).resolve()) for r in roots):
        raise BadRequestError("该目录不在允许同步的范围内", code="CONNECTOR_PATH_FORBIDDEN")
    return path


def scan(root: Path, recursive: bool) -> list[Path]:
    suffixes = supported_suffixes()
    candidates = root.rglob("*") if recursive else root.glob("*")
    files = []
    for item in sorted(candidates):
        name = item.name
        # 跳过 Office 临时文件、隐藏文件和不支持的格式
        if (not item.is_file() or name.startswith(("~$", ".~")) or name.startswith(".")
                or item.suffix.lower() not in suffixes):
            continue
        files.append(item)
    return files


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _ingest_file(db: Session, connector: Connector, run: SyncRun, path: Path, counts: dict[str, int]) -> tuple[str, str] | None:
    """处理一个文件并更新计数；返回需要执行的 (任务ID, 文档ID) 或 None。"""
    if path.stat().st_size > settings.max_upload_mb * BUFFER_SIZE:
        counts["rejected"] += 1
        return None
    digest = _digest(path)
    renew(db, SyncRun, run.id, run.execution_id)
    kb_id = connector.kb_id
    origin = str(path)
    key = connector_source_id(kb_id, origin)
    staged = None
    committed = False
    try:
        source = db.get(ConnectorSource, key, with_for_update=True, populate_existing=True)
        versions = db.scalars(select(Document).where(
            Document.kb_id == kb_id, Document.source_type == "connector", Document.origin_uri == origin,
        ).with_for_update().execution_options(populate_existing=True)).all()
        if any(d.active_job_id for d in versions):
            counts["unchanged"] += 1  # 已有任务时不抢占，下一轮同步再比较
            db.commit()
            return None
        document = next((d for d in versions if d.content_hash == digest), None)
        if document is not None and document.status in ("ready", "deleted"):
            # 来源退回当前可用版本时，也要撤销失败候选的重试资格。
            if document.status == "ready":
                if source is None:  # 升级前已发布的来源也要建立目标记录
                    db.add(ConnectorSource(id=key, target_id=document.id))
                else:
                    source.target_id = document.id
            counts["unchanged"] += 1
            db.commit()
            return None
        if document is None:
            if db.scalar(select(Document.id).where(Document.kb_id == kb_id, Document.managed_hash == digest)):
                counts["duplicates"] += 1
                db.commit()
                return None
            document_id = new_id("doc", 32)
            with path.open("rb") as stream:
                staged, actual, size = stage_upload(stream, path.name, document_id,
                                                   settings.max_upload_mb * BUFFER_SIZE)
            if actual != digest:
                raise ValueError("同步期间源文件已变化")
            document = Document(
                id=document_id, kb_id=kb_id, title=path.name, source_type="connector", source_uri=str(staged),
                origin_uri=origin, connector_id=connector.id, status="uploaded", department=connector.department,
                security_level=connector.security_level, tags=list(connector.tags or []),
                uploader=f"connector:{connector.name}", content_hash=digest, managed_hash=digest,
                file_size=size, chunk_count=0,
            )
            db.add(document)
        elif document.status == "inactive" and not any(d.status == "ready" for d in versions) and (
                not source or source.target_id == document.id):
            # 不因定时同步而重新启用人工停用的当前版本。
            counts["unchanged"] += 1
            db.commit()
            return None
        if source is None:
            db.add(ConnectorSource(id=key, target_id=document.id))
        else:
            source.target_id = document.id
        actor = authorize_task(db,run.id,connector)
        job = enqueue(db, document, f"connector:{connector.name}", actor=actor,action='connectors')
        db.commit()
        committed = True
    except IntegrityError:
        db.rollback()
        counts["duplicates"] += 1
    except Exception as exc:
        db.rollback()
        logger.warning("连接器文件登记失败：%s（%s）", path.name, type(exc).__name__)
        counts["rejected"] += 1
    finally:
        if staged is not None and not committed:
            staged.unlink(missing_ok=True)
    if not committed:
        return None
    counts["updated" if versions else "created"] += 1
    return job.id, document.id


def run_sync(connector_id: str, run_id: str) -> None:
    """执行一次同步（在后台线程中运行）。"""
    started = time.perf_counter()
    counts = {key: 0 for key in ("scanned", "created", "updated", "unchanged", "duplicates", "rejected")}
    pending: list[tuple[str, str]] = []
    message = None
    execution_id = new_id("sync", 32)
    with SessionLocal.begin() as claim:
        changed = claim.execute(update(SyncRun).where(
            SyncRun.id == run_id, SyncRun.connector_id == connector_id, SyncRun.status == "running",
            SyncRun.execution_id.is_(None), SyncRun.lease_expires_at > now(),
        ).values(execution_id=execution_id, lease_expires_at=deadline()))
        if changed.rowcount != 1:
            return
    with SessionLocal() as db, heartbeat(SessionLocal, SyncRun, run_id, execution_id):
        connector = db.get(Connector, connector_id)
        run = db.get(SyncRun, run_id)
        if connector is None or run is None:
            return
        try:
            authorize_task(db, run.id, connector)
            if connector.status != "active":
                raise ConflictError("连接器已停用")
            files = scan(resolve_path(connector.path), connector.recursive)
            counts["scanned"] = len(files)
            for path in files:
                outcome = _ingest_file(db, connector, run, path, counts)
                if outcome:
                    pending.append(outcome)
        except LeaseLost:
            return
        except Exception as exc:
            db.rollback()
            run.status = "failed"
            message = f"同步中断：{type(exc).__name__}"
            logger.exception("连接器同步失败：connector=%s", connector_id)
        else:
            run.status = "success"
        try:
            renew(db, SyncRun, run_id, execution_id)
        except LeaseLost:
            return
        run.lease_expires_at = None
        for key, value in counts.items():
            setattr(run, key, value)
        run.message = message
        run.duration_ms = int((time.perf_counter() - started) * 1000)
        connector.last_sync_at, connector.last_sync_status = run.created_at, run.status
        db.commit()
    # 入库任务串行执行，避免一次同步把模型和向量库打满
    for job_id, document_id in pending:
        process_document(job_id, document_id)


def lock_connector(db: Session, connector_id: str) -> Connector | None:
    # 手动登记、定时调度和配置变更都锁同一行；SQLite 不支持 SELECT FOR UPDATE。
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Connector).where(Connector.id == connector_id).values(status=Connector.status))
    return db.get(Connector, connector_id, with_for_update=True, populate_existing=True)


def running_sync(db: Session, connector_id: str) -> bool:
    return db.scalar(select(SyncRun.id).where(
        SyncRun.connector_id == connector_id, SyncRun.status == "running").limit(1).with_for_update()) is not None


def start_sync(db: Session, connector: Connector) -> SyncRun:
    """登记一次同步；调用方提交后再调用 launch_sync 在后台执行。"""
    current = lock_connector(db, connector.id)
    if not current or current.status != "active":
        raise ConflictError("连接器已停用", code="CONNECTOR_PAUSED")
    if running_sync(db, current.id):
        raise ConflictError("该连接器正在同步中", code="SYNC_RUNNING")
    return register_sync(db, current)


def register_sync(db: Session, connector: Connector) -> SyncRun:
    """仅在持有连接器行锁并排除运行中任务后调用。"""
    ensure_knowledge_base(db, connector.kb_id)
    resolve_path(connector.path)
    run = SyncRun(id=new_id("sync", 16), connector_id=connector.id, status="running", lease_expires_at=deadline())
    db.add(run)
    db.flush()
    return run


def launch_sync(run: SyncRun) -> None:
    """在后台线程执行同步。必须在同步记录提交之后调用，否则线程里读不到这条记录。"""
    threading.Thread(target=run_sync, args=(run.connector_id, run.id), name=f"sync-{run.id}", daemon=True).start()


def close_stale_runs(db: Session) -> int:
    """只关闭已过期或旧版没有租约的同步记录。"""
    changed = db.execute(update(SyncRun).where(SyncRun.status == "running", or_(
        SyncRun.lease_expires_at.is_(None), SyncRun.lease_expires_at <= now(),
    )).values(status="failed", message="同步租约已过期，可重新执行同步").execution_options(synchronize_session=False))
    db.commit()
    return changed.rowcount


def connector_stats(db: Session, kb_ids=None) -> dict:
    query = db.query(SyncRun)
    if kb_ids is not None:
        query = query.join(Connector, SyncRun.connector_id == Connector.id).filter(Connector.kb_id.in_(kb_ids))
    today = func.date(SyncRun.created_at)
    runs = query.filter(today == func.date(func.now())).all()
    return {
        "runs_today": len(runs),
        "created_today": sum(r.created for r in runs),
        "updated_today": sum(r.updated for r in runs),
        "failed_today": sum(1 for r in runs if r.status == "failed"),
        "running": sum(1 for r in query.filter(SyncRun.status == "running").all()),
    }


def document_count(db: Session, connector: Connector) -> int:
    """该连接器同步进来、且未删除的文档数。"""
    return db.scalar(select(func.count(Document.id)).where(
        Document.kb_id == connector.kb_id, Document.connector_id == connector.id,
        Document.status != "deleted")) or 0


def ensure_knowledge_base(db: Session, kb_id: str) -> KnowledgeBase:
    kb = db.get(KnowledgeBase, kb_id)
    if not kb:
        raise NotFoundError("knowledge_base", kb_id)
    if kb.status != "active":
        raise ConflictError("目标知识库未启用", code="KB_NOT_ACTIVE")
    return kb
