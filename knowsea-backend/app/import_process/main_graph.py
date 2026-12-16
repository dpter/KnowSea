"""阶段图：格式分流 → 解析 → 可选图片理解 → 切片 → 向量化 → 索引 → 发布。"""
from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path, PurePosixPath
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.clients.minio_client import upload_bytes_to_minio, upload_file_to_minio
from app.core.config import settings
from app.core.errors import ConflictError
from app.core.utils import new_id
from app.db.leases import renew
from app.db.models import Chunk, Document, IngestJob
from app.db.publication import retire_connector_versions
from app.import_process.context import build_context_notes
from app.import_process.run_log import LogLevel, append_run_log, emit_run_log
from app.import_process.source import restore_source, supported_suffixes
from app.import_process.tracing import IngestTrace, trace_node
from app.integrations.parsers import get_parser
from app.integrations.parsers.base import ParsedDocument
from app.integrations.parsers.mineru import MinerUParser
from app.integrations.parsers.office import OFFICE_SUFFIXES, OfficeParser
from app.integrations.parsers.stub import StubParser
from app.integrations.vectorstores import get_vector_store
from app.lm.embedding import generate_embeddings
from app.services.chunk_quality import build_search_text, score_chunk
from app.services.chunking import chunk_blocks
from app.services import profiles
from app.services.model_tuning import embedding_batch
from app.services.tables import strip_image_refs


class ImportState(TypedDict, total=False):
    source: Path
    parsed: ParsedDocument
    indexed: int
    chunk_count: int


class WorkflowError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ImportRun:
    def __init__(self, db: Session, document: Document, job: IngestJob, started: float):
        self.db, self.document, self.job = db, document, job
        self.trace: IngestTrace | None = None
        # Each attempt gets fresh IDs, so an old or failed run cannot overwrite a published index.
        self.revision = job.execution_id
        if not self.revision:
            raise ValueError("入库任务尚未领取")
        self.started = started
        self.profile = profiles.active(db) if settings.vector_store == "milvus" else None
        self.store = get_vector_store(self.profile)
        self.vector_batches: list[list[dict]] = []
        self.attempted_ids: list[str] = []
        self.retired_ids: list[str] = []

    def record_stage(self, name: str, detail: str | None = None) -> None:
        self.job.stage = name
        elapsed = int((time.perf_counter() - self.started) * 1000)
        event: dict[str, str | int] = {"stage": name, "elapsed_ms": elapsed}
        if detail:
            event["detail"] = detail
        # Replace the list so the ORM persists the JSON change.
        self.job.stage_history = [*(self.job.stage_history or []), event]

    def stage(self, name: str, detail: str | None = None) -> None:
        self.record_stage(name, detail)
        self.log(f"开始：{detail or name}")

    def log(self, message: str, level: LogLevel = "INFO") -> None:
        renew(self.db, IngestJob, self.job.id, self.revision)
        append_run_log(self.job, self.started, message, level)
        self.db.commit()
        emit_run_log(self.job, message, level)

    def entry(self, _: ImportState) -> ImportState:
        self.stage("validating", "校验原件及内容指纹；已配置 MinIO 时尝试备份")
        source = restore_source(self.document)
        if source.suffix not in supported_suffixes():
            raise WorkflowError("FILE_TYPE_NOT_ALLOWED", "该格式未配置可用的解析器")
        self.log("原件校验通过")
        if settings.minio_endpoint and not self.document.object_uri:
            self.log("开始备份原件到 MinIO")
            prefix = settings.minio_pdf_dir.strip("/") or "originals"
            key = f"{prefix}/{source.parent.name}/{source.name}"
            try:
                object_uri = upload_file_to_minio(source, key)
            except Exception:
                self.log("MinIO 原件备份失败，继续使用本地原件", "WARNING")
            else:
                self.document.object_uri = object_uri
                self.log("MinIO 原件备份完成")
        return {"source": source}

    def parse_pdf(self, state: ImportState) -> ImportState:
        self.stage("parsing", "通过 MinerU 提取 PDF 内容和可用的页码")
        parser = get_parser()
        options = {"display_name": self.document.title}
        if isinstance(parser, MinerUParser):
            parsed = parser.parse(state["source"], **options, on_progress=self.log)
        else:
            parsed = parser.parse(state["source"], **options)
        return self.parsed_result(parsed)

    def parsed_result(self, parsed: ParsedDocument) -> ImportState:
        pages = len({block.page_no for block in parsed.blocks if block.page_no is not None})
        page_info = f"，覆盖 {pages} 个有页码的页面" if pages else "，未记录页码"
        self.log(f"解析完成：提取 {len(parsed.blocks)} 个内容块{page_info}")
        return {"parsed": parsed}

    def parse_text(self, state: ImportState) -> ImportState:
        self.stage("parsing", "在本地读取 UTF-8 文本，不调用 MinerU")
        try:
            parsed = StubParser().parse(state["source"])
        except UnicodeError as exc:
            raise WorkflowError("INVALID_TEXT_ENCODING", "文本或 Markdown 必须使用 UTF-8 编码") from exc

        return self.parsed_result(parsed)

    def parse_office(self, state: ImportState) -> ImportState:
        self.stage("parsing", "在本地解析 Word / Excel / PPT，保留章节与表格")
        try:
            parsed = OfficeParser().parse(state["source"], display_name=self.document.title)
        except ValueError as exc:
            raise WorkflowError("INVALID_OFFICE_FILE", str(exc)) from exc
        return self.parsed_result(parsed)

    def enhance_images(self, state: ImportState) -> ImportState:
        from app.import_process.images import enrich_images
        self.stage("image_enrichment", "为解析出的图片生成检索辅助描述")
        parsed = enrich_images(state["parsed"])
        self.log("图片增强步骤结束")
        return {"parsed": parsed}

    def split(self, state: ImportState) -> ImportState:
        self.stage("chunking", "按解析结构切分正文，保留可用的页码和章节")
        blocks = chunk_blocks(state["parsed"].blocks)
        if not blocks:
            raise WorkflowError("EMPTY_PARSE_RESULT", "未解析到可入库的内容")
        # Contextual Retrieval：可选地为每个切片生成情境说明，拼进检索文本
        notes = build_context_notes(self.document.title, blocks)
        enriched = sum(1 for note in notes if note)
        stored_images = self._store_images(state["parsed"].images)

        records: list[dict] = []
        carried: list[str] = []
        for order, block in enumerate(blocks):
            refs = block.all_image_refs()
            body = strip_image_refs(block.content).strip()
            if not body:
                # 纯图片块没有可检索文字：挂到前一个切片（没有就挂到下一个），
                # 这样引用正文时图片能一起带出来，而不是变成一条只有哈希路径的废切片
                if records:
                    records[-1]["refs"].extend(refs)
                else:
                    carried.extend(refs)
                continue
            records.append({
                "block": block,
                "body": body,
                "refs": refs + carried,
                "note": block.retrieval_note or (notes[order] if order < len(notes) else None),
            })
            carried = []

        if not records:
            raise WorkflowError("EMPTY_PARSE_RESULT", "未解析到可入库的内容")

        image_count = 0
        scores: list[float] = []
        for order, record in enumerate(records):
            block = record["block"]
            images = [
                {"ref": ref, "name": stored_images[ref]["name"],
                 "object_uri": stored_images[ref]["object_uri"]}
                for ref in dict.fromkeys(record["refs"]) if ref in stored_images
            ]
            image_count += len(images)
            section_path = (block.section_path or "")[:255] or None
            scores.append(score_chunk(record["body"], section_path, record["note"]))
            self.db.add(Chunk(
                id=new_id("ck", 32), document_id=self.document.id, kb_id=self.document.kb_id,
                content=record["body"],
                search_text=build_search_text(self.document.title, section_path, record["note"], record["body"]),
                retrieval_note=record["note"],
                image_refs=images,
                page_no=block.page_no, section_path=section_path,
                block_order=order, block_type=block.block_type,
                tags=list(self.document.tags or []), vector_status="pending",
                quality_score=scores[-1],
                ingest_revision=self.revision,
            ))
        low = sum(1 for value in scores if value < 0.5)
        detail = f"切分完成：暂存 {len(records)} 个切片，发布前不可检索"
        if low:
            detail += f"，其中 {low} 个质量分偏低，可在切片管理中查看"
        if settings.context_enrichment_enabled:
            detail += f"，其中 {enriched} 个已补情境说明"
        if image_count:
            detail += f"，关联图片 {image_count} 张"
        self.log(detail)
        return {"chunk_count": len(records)}

    def _store_images(self, images: dict[str, bytes]) -> dict[str, dict[str, str]]:
        """把解析出的图片写入对象存储，返回 {原始引用: {name, object_uri}}。

        图片入库与视觉增强互不影响：这里只搬运字节，不调用任何模型。
        未配置对象存储或上传失败时跳过，图片不影响正文入库。
        """
        if not images or not settings.ingest_image_store or not settings.minio_endpoint:
            return {}
        prefix = (settings.minio_img_dir or "images").strip("/")
        stored: dict[str, dict[str, str]] = {}
        failed = 0
        for ref, payload in images.items():
            name = PurePosixPath(ref).name
            if not name or len(payload) > settings.ingest_image_max_bytes:
                continue
            suffix = PurePosixPath(name).suffix.lower()
            content_type = "image/png" if suffix == ".png" else "image/jpeg"
            # 用引用哈希做前缀，避免不同目录下同名图片互相覆盖
            key = f"{prefix}/{self.document.id}/{hashlib.sha1(ref.encode('utf-8')).hexdigest()[:10]}-{name}"
            try:
                object_uri = upload_bytes_to_minio(payload, key, content_type=content_type)
            except Exception as exc:
                failed += 1
                self.log(f"图片写入对象存储失败：{type(exc).__name__}", "WARNING")
                continue
            stored[ref] = {"name": f"{hashlib.sha1(ref.encode('utf-8')).hexdigest()[:10]}-{name}",
                           "object_uri": object_uri}
        if stored:
            self.log(f"图片已入库 {len(stored)} 张" + (f"，{failed} 张失败" if failed else ""))
        elif failed:
            self.log(f"图片入库失败 {failed} 张，正文不受影响", "WARNING")
        return stored

    def embed(self, _: ImportState) -> ImportState:
        self.stage("embedding", "为切片生成检索向量")
        if settings.vector_store != "milvus":
            raise WorkflowError("INDEX_BACKEND_UNSUPPORTED", "当前向量后端未实现入库")
        chunks = self.db.scalars(select(Chunk).where(
            Chunk.document_id == self.document.id, Chunk.ingest_revision == self.revision,
        ).order_by(Chunk.block_order)).all()
        batch_size = embedding_batch(self.db)
        self.db.commit()  # 不在调用外部模型时持有读事务
        want_sparse = settings.milvus_hybrid
        sparse_count = 0
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start:start + batch_size]
            result = profiles.docs(self.profile, [c.search_text or c.content for c in batch], generate_embeddings)
            dense = result.get("dense") if result else None
            if dense is None or len(dense) != len(batch) or any(
                len(vector) != self.profile.dimension or not all(math.isfinite(v) for v in vector)
                or not any(vector) for vector in dense
            ):
                raise WorkflowError("EMBEDDING_INCOMPLETE", "向量模型没有返回完整的有效向量")
            sparse = (result.get("sparse") or []) if result else []
            if want_sparse and (len(sparse) != len(batch) or any(
                    not row or not all(map(math.isfinite, row.values())) for row in sparse)):
                # 稀疏向量缺失时不能静默降级：混合检索依赖它，否则精确术语召不回来
                raise WorkflowError("EMBEDDING_INCOMPLETE", "向量模型没有返回完整的稀疏向量")
            items = []
            for index, (chunk, vector) in enumerate(zip(batch, dense, strict=True)):
                item = {"chunk_id": chunk.id, "kb_id": chunk.kb_id, "dense_vector": vector}
                sparse_vector = sparse[index] if index < len(sparse) else None
                if sparse_vector:
                    item["sparse_vector"] = sparse_vector
                    sparse_count += 1
                items.append(item)
            self.vector_batches.append(items)
        self.log(
            f"向量化完成：{len(chunks)} 个切片，向量维度 {self.profile.dimension}"
            + (f"，稀疏向量 {sparse_count} 条" if want_sparse else "，未启用稀疏向量")
        )
        return {}

    def index(self, state: ImportState) -> ImportState:
        self.stage("indexing", "写入 Milvus 并核对确认数量" if settings.vector_store == "milvus"
                   else "使用业务库切片进行关键词检索，不写入向量库")
        if settings.vector_store == "keyword":
            self.log("关键词模式：跳过向量化及外部索引写入")
            return {"indexed": state["chunk_count"]}
        total = 0
        for batch in self.vector_batches:
            self.attempted_ids.extend(item["chunk_id"] for item in batch)
            written = self.store.upsert(batch)
            if written != len(batch):
                raise WorkflowError("INDEX_INCOMPLETE", "向量索引写入数量与预期不符")
            total += written
        self.vector_batches.clear()
        self.log(f"Milvus 已确认写入 {total} 条向量")
        return {"indexed": total}

    def publish(self, state: ImportState) -> ImportState:
        self.stage("publishing", "确认切片和索引完整后，发布当前文档版本")
        from app.services.access import authorize_task
        authorize_task(self.db,self.job.id,self.document)
        if not state["chunk_count"] or state["indexed"] != state["chunk_count"]:
            raise WorkflowError("INDEX_INCOMPLETE", "索引不完整，无法发布")
        renew(self.db, IngestJob, self.job.id, self.revision)
        # 只淘汰上个已发布版本；其他批次的暂存切片由对应的回收器处理。
        from app.services.publications import managed, stage
        review = managed(self.db, self.document.kb_id, lock=True)
        old_filter = (Chunk.document_id == self.document.id,
                      Chunk.ingest_revision == self.document.active_revision)
        old_ids = list(self.db.scalars(select(Chunk.id).where(*old_filter)))
        uses_milvus = settings.vector_store == "milvus"
        profiles.note_write(self.db, self.profile)
        updated = self.db.execute(update(Chunk).where(Chunk.document_id == self.document.id,
            Chunk.ingest_revision == self.revision).values(
            vector_status="ready",
            # Milvus uses chunk_id as its explicit primary key (auto_id=False).
            vector_id=Chunk.id if uses_milvus else None,
            embedding_model=self.profile.name[:64] if uses_milvus else None,
        ))
        if updated.rowcount != state["chunk_count"]:
            raise WorkflowError("PUBLISH_INCOMPLETE", "待发布切片数量与预期不符")
        if review:
            owned = self.db.execute(update(Document).where(Document.id == self.document.id,
                Document.active_job_id == self.job.id).values(active_job_id=None))
            if owned.rowcount != 1:
                raise ConflictError("任务已不再持有该文档", code="JOB_NOT_ACTIVE")
            self.db.refresh(self.document)
            if self.document.source_type != "upload":
                raise ConflictError("受控知识域仅支持审核上传的文档")
            stage(self.db, self.document, self.revision, self.job.operator,
                  "reingest" if self.document.active_revision else "upload", state["chunk_count"])
            self.document.active_job_id = None
            message = "索引完成，待知识负责人审核发布"
            old_ids = []
        else:
            retire_connector_versions(self.db, self.document)
            current = self.db.execute(update(Document).where(Document.id == self.document.id,
                Document.active_job_id == self.job.id).values(active_revision=self.revision,
                active_job_id=None, status="ready", chunk_count=state["chunk_count"]))
            if current.rowcount != 1:
                raise ConflictError("任务已不再持有该文档", code="JOB_NOT_ACTIVE")
            self.db.execute(delete(Chunk).where(*old_filter))
            message = f"已发布 {state['chunk_count']} 个切片，可在知识库中检索"
        self.record_stage("review" if review else "ready", message)
        self.job.status = "success"
        self.job.lease_expires_at = None
        self.job.duration_ms = int(self.job.stage_history[-1]["elapsed_ms"])
        append_run_log(self.job, self.started, message)
        self.db.commit()
        self.retired_ids = old_ids
        emit_run_log(self.job, message)
        return {}


def _parse_route(state: ImportState) -> str:
    suffix = state["source"].suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    return "office" if suffix in OFFICE_SUFFIXES else "text"


def build_import_graph(run: ImportRun):
    graph = StateGraph(ImportState)
    for name in ("entry", "parse_pdf", "parse_text", "parse_office", "enhance_images", "split", "embed",
                 "index", "publish"):
        graph.add_node(name, trace_node(name, getattr(run, name), run.trace))
    graph.add_edge(START, "entry")
    graph.add_conditional_edges("entry", _parse_route,
                                {"pdf": "parse_pdf", "text": "parse_text", "office": "parse_office"})
    def image_route(state: ImportState) -> str:
        return "images" if settings.ingest_image_enrichment and state["parsed"].images else "split"
    for node in ("parse_pdf", "parse_text", "parse_office"):
        graph.add_conditional_edges(node, image_route, {"images": "enhance_images", "split": "split"})
    graph.add_edge("enhance_images", "split")
    graph.add_conditional_edges("split", lambda _: "index" if settings.vector_store == "keyword" else "embed",
                                {"index": "index", "embed": "embed"})
    graph.add_edge("embed", "index")
    graph.add_edge("index", "publish")
    graph.add_edge("publish", END)
    return graph.compile()
