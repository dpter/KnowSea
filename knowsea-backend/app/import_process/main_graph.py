"""阶段图：格式分流 → 解析 → 可选图片理解 → 切片 → 向量化 → 索引 → 发布。"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.clients.minio_client import upload_file_to_minio
from app.core.config import settings
from app.core.errors import ConflictError
from app.core.utils import new_id
from app.db.models import Chunk, Document, IngestJob
from app.import_process.run_log import LogLevel, append_run_log, emit_run_log
from app.import_process.source import restore_source, supported_suffixes
from app.integrations.parsers import get_parser
from app.integrations.parsers.base import ParsedDocument
from app.integrations.parsers.mineru import MinerUParser
from app.integrations.parsers.stub import StubParser
from app.integrations.vectorstores import get_vector_store
from app.lm.embedding import generate_embeddings
from app.services.chunking import chunk_blocks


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
        # Each attempt gets fresh IDs, so an old or failed run cannot overwrite a published index.
        self.revision = new_id("rev", 32)
        self.started = started
        self.store = get_vector_store()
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
        for order, block in enumerate(blocks):
            ident = new_id("ck", 32)
            self.db.add(Chunk(
                id=ident, document_id=self.document.id, kb_id=self.document.kb_id,
                content=block.content, search_text="\n".join(filter(None, (
                    self.document.title, block.section_path, block.retrieval_note, block.content))),
                page_no=block.page_no, section_path=(block.section_path or "")[:255] or None,
                block_order=order, block_type=block.block_type,
                tags=list(self.document.tags or []), vector_status="pending",
                ingest_revision=self.revision,
            ))
        self.log(f"切分完成：暂存 {len(blocks)} 个切片，发布前不可检索")
        return {"chunk_count": len(blocks)}

    def embed(self, _: ImportState) -> ImportState:
        self.stage("embedding", "为切片生成检索向量")
        if settings.vector_store != "milvus":
            raise WorkflowError("INDEX_BACKEND_UNSUPPORTED", "当前向量后端未实现入库")
        chunks = self.db.scalars(select(Chunk).where(
            Chunk.document_id == self.document.id, Chunk.ingest_revision == self.revision,
        ).order_by(Chunk.block_order)).all()
        self.db.commit()  # 不在调用外部模型时持有读事务
        for start in range(0, len(chunks), 5):
            batch = chunks[start:start + 5]
            result = generate_embeddings([c.search_text or c.content for c in batch])
            dense = result.get("dense") if result else None
            if dense is None or len(dense) != len(batch) or any(
                len(vector) != settings.embedding_dim or not all(math.isfinite(v) for v in vector)
                or not any(vector) for vector in dense
            ):
                raise WorkflowError("EMBEDDING_INCOMPLETE", "向量模型没有返回完整的有效向量")
            self.vector_batches.append([
                {"chunk_id": chunk.id, "kb_id": chunk.kb_id, "dense_vector": vector}
                for chunk, vector in zip(batch, dense, strict=True)
            ])
        self.log(f"向量化完成：{len(chunks)} 个切片，向量维度 {settings.embedding_dim}")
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
        if not state["chunk_count"] or state["indexed"] != state["chunk_count"]:
            raise WorkflowError("INDEX_INCOMPLETE", "索引不完整，无法发布")
        old_filter = (Chunk.document_id == self.document.id,
                      or_(Chunk.ingest_revision.is_(None), Chunk.ingest_revision != self.revision))
        old_ids = list(self.db.scalars(select(Chunk.id).where(*old_filter)))
        uses_milvus = settings.vector_store == "milvus"
        updated = self.db.execute(update(Chunk).where(Chunk.document_id == self.document.id,
            Chunk.ingest_revision == self.revision).values(
            vector_status="ready",
            # Milvus uses chunk_id as its explicit primary key (auto_id=False).
            vector_id=Chunk.id if uses_milvus else None,
            embedding_model=(settings.bge_m3_path or settings.bge_m3) if uses_milvus else None,
        ))
        if updated.rowcount != state["chunk_count"]:
            raise WorkflowError("PUBLISH_INCOMPLETE", "待发布切片数量与预期不符")
        current = self.db.execute(update(Document).where(Document.id == self.document.id,
            Document.active_job_id == self.job.id).values(active_revision=self.revision,
            active_job_id=None, status="ready", chunk_count=state["chunk_count"]))
        if current.rowcount != 1:
            raise ConflictError("任务已不再持有该文档", code="JOB_NOT_ACTIVE")
        self.db.execute(delete(Chunk).where(*old_filter))
        message = f"已发布 {state['chunk_count']} 个切片，可在知识库中检索"
        self.record_stage("ready", message)
        self.job.status = "success"
        self.job.duration_ms = int(self.job.stage_history[-1]["elapsed_ms"])
        append_run_log(self.job, self.started, message)
        self.db.commit()
        self.retired_ids = old_ids
        emit_run_log(self.job, message)
        return {}


def build_import_graph(run: ImportRun):
    graph = StateGraph(ImportState)
    for name in ("entry", "parse_pdf", "parse_text", "enhance_images", "split", "embed", "index", "publish"):
        graph.add_node(name, getattr(run, name))
    graph.add_edge(START, "entry")
    graph.add_conditional_edges("entry", lambda s: "pdf" if s["source"].suffix == ".pdf" else "text",
                                {"pdf": "parse_pdf", "text": "parse_text"})
    def image_route(state: ImportState) -> str:
        return "images" if settings.ingest_image_enrichment and state["parsed"].images else "split"
    for node in ("parse_pdf", "parse_text"):
        graph.add_conditional_edges(node, image_route, {"images": "enhance_images", "split": "split"})
    graph.add_edge("enhance_images", "split")
    graph.add_conditional_edges("split", lambda _: "index" if settings.vector_store == "keyword" else "embed",
                                {"index": "index", "embed": "embed"})
    graph.add_edge("embed", "index")
    graph.add_edge("index", "publish")
    graph.add_edge("publish", END)
    return graph.compile()
