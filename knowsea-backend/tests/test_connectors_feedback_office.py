"""反馈闭环、本地目录连接器、Office 文档入库测试。"""
import io
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

from docx import Document as Docx
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pptx import Presentation
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError
from app.db.base import Base, get_db
from app.db.models import Chunk, Connector, Document, EvaluationCase, EvaluationSet, Feedback, IngestJob, \
    KnowledgeBase, SyncRun
from app.import_process.source import supported_suffixes
from app.integrations.parsers.office import OfficeParser
from app.main import app
from app.services import connectors
from app.services.ingest import process_document

PREFIX = "/api/v1"


def build_docx(path: Path, body: str) -> bytes:
    doc = Docx()
    doc.add_heading("点检手册", 1)
    doc.add_paragraph("介绍")
    doc.add_heading("日常点检", 2)
    doc.add_paragraph(body)
    table = doc.add_table(rows=3, cols=2)
    for index, row in enumerate([["项目", "标准"], ["油位", "中线"], ["气压", "0.6MPa"]]):
        for column, value in enumerate(row):
            table.cell(index, column).text = value
    doc.save(str(path))
    return path.read_bytes()


class Fixture(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.temp = Path(temp)
        self.engine = create_engine(f"sqlite:///{Path(temp, 'test.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id="kb", name="制度库"))
            db.add(EvaluationSet(id="set", name="黄金集", kb_ids=["kb"]))
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: self.database}))
        self.enterContext(patch.multiple(settings, auth_enabled=False))
        self.client = TestClient(app)  # No lifespan: never touch the configured business database.
        self.addCleanup(self.client.close)

    def database(self):
        with self.sessions() as db:
            yield db


class OfficeParserTests(TestCase):
    def test_all_office_suffixes_are_supported_for_upload(self):
        self.assertTrue({".docx", ".xlsx", ".pptx"} <= supported_suffixes())

    def test_docx_headings_build_section_path_and_tables_become_markdown(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "a.docx"
        build_docx(path, "每日开机后检查油位。")
        parsed = OfficeParser().parse(path)
        self.assertEqual([b.section_path for b in parsed.blocks],
                         ["点检手册", "点检手册 / 日常点检", "点检手册 / 日常点检"])
        self.assertEqual(parsed.blocks[-1].block_type, "table")
        self.assertIn("| 项目 | 标准 |", parsed.blocks[-1].content)
        self.assertIn("| 油位 | 中线 |", parsed.blocks[-1].content)

    def test_xlsx_uses_sheet_name_as_section_and_first_row_as_header(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "b.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "配件"
        for row in [["名称", "周期"], ["滤芯", "3 个月"], ["密封圈|O 型", "6 个月"]]:
            sheet.append(row)
        workbook.save(str(path))
        parsed = OfficeParser().parse(path)
        self.assertEqual(len(parsed.blocks), 1)
        self.assertEqual(parsed.blocks[0].section_path, "工作表 配件")
        self.assertIn("| 名称 | 周期 |", parsed.blocks[0].content)
        self.assertIn("密封圈\\|O 型", parsed.blocks[0].content)  # 单元格里的竖线被转义，不会破坏表格
        self.assertEqual(OfficeParser().parse(path).parser_name, "openpyxl")

    def test_pptx_records_slide_number_as_page(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "c.pptx"
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "安全培训"
        slide.placeholders[1].text = "紧急停机\n上报流程"
        presentation.save(str(path))
        parsed = OfficeParser().parse(path)
        self.assertEqual(len(parsed.blocks), 1)
        self.assertEqual((parsed.blocks[0].page_no, parsed.blocks[0].section_path), (1, "第 1 页"))
        self.assertTrue(parsed.blocks[0].content.startswith("安全培训"))

    def test_corrupt_file_raises_value_error(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "bad.docx"
        path.write_bytes(b"not a zip")
        with self.assertRaises(ValueError):
            OfficeParser().parse(path)


class OfficeIngestTests(Fixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.multiple(settings, vector_store="keyword", parser_backend="stub",
            upload_dir=str(self.temp / "uploads"), allowed_upload_exts=".pdf,.md,.txt,.docx,.xlsx,.pptx",
            minio_endpoint="", ingest_image_enrichment=False, embedding_dim=2,
            max_upload_files=12, max_upload_mb=5, max_upload_batch_mb=10))
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        self.enterContext(patch("app.services.retrieval.rerank_docs", side_effect=lambda q, rows: (rows, False)))

    def test_docx_upload_is_parsed_locally_with_sections(self):
        payload = build_docx(self.temp / "src.docx", "每日开机后需要检查油位是否处于标尺中线，并确认气压表读数在绿色区间内，检查完成后记录点检结果。")
        response = self.client.post(f"{PREFIX}/knowledge-bases/kb/documents/upload",
                                    files=[("files", ("点检手册.docx", io.BytesIO(payload), "application/octet-stream"))])
        self.assertEqual(response.status_code, 202, response.text)
        item = response.json()["items"][0]
        self.assertEqual(item["status"], "created", item)

        with self.sessions() as db:
            document = db.get(Document, item["document_id"])
            self.assertEqual(document.source_type, "upload")
        process_document(item["job_id"], item["document_id"])

        with self.sessions() as db:
            job = db.get(IngestJob, item["job_id"])
            chunks = db.scalars(select(Chunk).where(Chunk.document_id == item["document_id"])).all()
        self.assertEqual((job.status, job.error_code), ("success", None))
        self.assertTrue(any(c.section_path and c.section_path.endswith("日常点检") for c in chunks))
        self.assertTrue(any(c.block_type == "table" for c in chunks))
        self.assertTrue(all(c.quality_score > 0 for c in chunks))
        self.assertTrue(any("本地解析 Word" in log["message"] for log in job.run_logs))

    def test_upload_page_lists_office_formats(self):
        response = self.client.get(f"{PREFIX}/knowledge-bases/upload-capabilities")
        self.assertTrue({".docx", ".xlsx", ".pptx"} <= set(response.json()["extensions"]))


class FeedbackFlowTests(Fixture):
    def setUp(self):
        super().setUp()
        with self.sessions.begin() as db:
            db.add(Document(id="doc", kb_id="kb", title="差旅制度", status="ready", active_revision="rev"))
            db.add(Chunk(id="c1", document_id="doc", kb_id="kb", content="住宿标准为每人 500 元。",
                         vector_status="ready", ingest_revision="rev", block_order=0))
            db.add(Feedback(id="fb-miss", source="chat", question="年假怎么算？", feedback_type="miss",
                            status="pending", priority="高", kb_id="kb", citations=[]))
            db.add(Feedback(id="fb-wrong", source="chat", question="差旅住宿标准是多少？",
                            answer="是 300 元。", feedback_type="correct", status="pending", priority="中", kb_id="kb",
                            citations=[{"chunk_id": "c1", "document_title": "差旅制度"}]))
            db.add(Feedback(id="fb-open", source="api", question="怎么报销？", feedback_type="dislike",
                            status="pending", priority="高", kb_id="kb", citations=[{"chunk_id": "c1"}]))

    def test_stats_summarise_the_queue(self):
        body = self.client.get(f"{PREFIX}/chat/feedback/stats").json()
        self.assertEqual((body["pending"], body["high_priority"], body["backflowed"]), (3, 2, 0))
        self.assertEqual(body["kb_names"]["kb"], "制度库")

    def test_correct_feedback_becomes_an_evaluation_case(self):
        response = self.client.patch(f"{PREFIX}/chat/feedback/fb-wrong", json={
            "issue_type": "资料过期", "backflow": "evalset", "set_id": "set", "resolution": "已确认应为 500 元"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["status"], body["backflow_target"]), ("backflowed", "evalset"))
        self.assertEqual(body["started_jobs"], [])
        with self.sessions() as db:
            case = db.get(EvaluationCase, body["eval_case_id"])
            self.assertEqual(case.question, "差旅住宿标准是多少？")
            # 纠错类反馈没有另填正确答案时，沿用用户提交的纠正内容
            self.assertEqual(case.expected_answer, "是 300 元。")
            self.assertEqual(case.expected_docs, ["doc"])
            self.assertEqual(case.tags, ["来自反馈", "correct", "资料过期"])
            listed = self.client.get(f"{PREFIX}/chat/feedback", params={"status": "backflowed"}).json()
        self.assertEqual([f["id"] for f in listed], ["fb-wrong"])

    def test_feedback_can_be_sent_back_to_reingest_cited_documents(self):
        # 后台任务会在响应后执行；这份文档没有受管原件，任务会在校验原件时失败
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        response = self.client.patch(f"{PREFIX}/chat/feedback/fb-wrong", json={
            "backflow": "document", "resolution": "切片已修正，重新入库"})
        self.assertEqual(response.status_code, 200, response.text)
        started = response.json()["started_jobs"]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["document_id"], "doc")
        with self.sessions() as db:
            job = db.get(IngestJob, started[0]["job_id"])
        self.assertEqual((job.status, job.error_code), ("failed", "UNMANAGED_SOURCE"))

    def test_feedback_without_citations_cannot_trigger_reingest(self):
        response = self.client.patch(f"{PREFIX}/chat/feedback/fb-miss", json={"backflow": "document"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "NO_CITED_DOCUMENT")

    def test_claim_and_ignore(self):
        claimed = self.client.patch(f"{PREFIX}/chat/feedback/fb-open", json={"status": "processing"})
        self.assertEqual((claimed.json()["status"], claimed.json()["handler"]), ("processing", "dev"))
        ignored = self.client.patch(f"{PREFIX}/chat/feedback/fb-open", json={"status": "ignored"})
        self.assertEqual(ignored.json()["status"], "ignored")
        self.assertIsNotNone(ignored.json()["handled_at"])

    def test_empty_update_is_rejected(self):
        response = self.client.patch(f"{PREFIX}/chat/feedback/fb-miss", json={})
        self.assertEqual(response.status_code, 400)


class ConnectorTests(Fixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.multiple(settings, upload_dir=str(self.temp / "uploads"), max_upload_mb=5,
                                         allowed_upload_exts=".pdf,.md,.txt,.docx", vector_store="keyword"))
        # 同步线程自带数据库会话，必须指到这个临时库
        self.enterContext(patch("app.services.connectors.SessionLocal", self.sessions))
        self.enterContext(patch.object(connectors, "process_document"))
        self.source = self.temp / "policy"
        (self.source / "sub").mkdir(parents=True)
        (self.source / "a.md").write_text("# 制度\n第一条 本办法适用于全体员工。", encoding="utf-8")
        (self.source / "sub" / "b.docx").write_bytes(build_docx(self.temp / "tmp.docx", "点检要求正文。"))
        (self.source / "~$c.docx").write_bytes(b"temp")
        (self.source / "d.png").write_bytes(b"not supported")

    def create(self, **overrides):
        payload = {"name": "制度目录", "kb_id": "kb", "path": str(self.source), **overrides}
        return self.client.post(f"{PREFIX}/connectors", json=payload)

    def sync(self, connector_id: str) -> SyncRun:
        with self.sessions() as db:
            run = connectors.start_sync(db, db.get(Connector, connector_id))
            db.commit()
            connectors.launch_sync(run)
            for thread in [t for t in threading.enumerate() if t.name.startswith("sync-")]:
                thread.join(10)
            db.expire_all()  # 线程已提交，丢弃本会话里的旧对象后重新读取
            return db.get(SyncRun, run.id)

    def test_create_validates_directory(self):
        self.assertEqual(self.create(path=str(self.temp / "missing")).status_code, 400)
        self.assertEqual(self.create(path=str(self.source / "a.md")).status_code, 400)
        self.assertEqual(self.create(kb_id="nope").status_code, 404)
        self.assertEqual(self.create().status_code, 201)

    def test_sync_registers_files_as_connector_documents(self):
        connector_id = self.create().json()["id"]
        run = self.sync(connector_id)
        self.assertEqual((run.status, run.scanned, run.created), ("success", 2, 2))
        with self.sessions() as db:
            docs = db.scalars(select(Document).where(Document.connector_id == connector_id)).all()
            jobs = db.scalars(select(IngestJob).where(IngestJob.document_id.in_([d.id for d in docs]))).all()
        self.assertEqual({d.title for d in docs}, {"a.md", "b.docx"})
        self.assertTrue(all(d.source_type == "connector" for d in docs))
        self.assertTrue(all(d.origin_uri and d.origin_uri.endswith(d.title) for d in docs))
        # 受管原件已复制进上传目录，源目录变化不会影响已入库的内容
        self.assertTrue(all(Path(d.source_uri).is_file() and not Path(d.source_uri).is_relative_to(self.source)
                            for d in docs))
        # 任务来源继承自文档，任务中心会把它归为业务系统来源
        self.assertEqual({j.source_type for j in jobs}, {"connector"})
        listed = self.client.get(f"{PREFIX}/connectors").json()
        self.assertEqual(listed[0]["document_count"], 2)
        self.assertEqual(listed[0]["kb_name"], "制度库")

    def finish_ingest(self):
        # 入库任务在测试里被替换成了空操作；这里模拟它成功结束后的文档状态
        with self.sessions.begin() as db:
            pending = select(Document).where(Document.active_job_id.isnot(None))
            for document in db.scalars(pending).all():
                document.status, document.active_job_id = "ready", None

    def test_resync_detects_unchanged_updated_and_new_files(self):
        connector_id = self.create().json()["id"]
        self.sync(connector_id)
        self.finish_ingest()
        (self.source / "a.md").write_text("# 制度\n第一条 本办法已修订。", encoding="utf-8")
        (self.source / "sub" / "c.txt").write_text("新增的说明文件。", encoding="utf-8")
        run = self.sync(connector_id)
        self.assertEqual((run.status, run.created, run.updated, run.unchanged), ("success", 1, 1, 1))
        with self.sessions() as db:
            versions = db.scalars(select(Document).where(
                Document.connector_id == connector_id, Document.title == "a.md")).all()
        self.assertEqual(sorted(d.status for d in versions), ["inactive", "reprocessing"])  # 旧版停用，新版排队入库

    def test_identical_content_under_two_paths_counts_as_duplicate(self):
        connector_id = self.create(recursive=False).json()["id"]
        (self.source / "copy.md").write_text((self.source / "a.md").read_text(encoding="utf-8"), encoding="utf-8")
        run = self.sync(connector_id)
        self.assertEqual((run.created, run.duplicates), (1, 1))

    def test_paused_connector_and_bad_directory_block_sync(self):
        connector_id = self.create().json()["id"]
        self.assertEqual(self.client.patch(f"{PREFIX}/connectors/{connector_id}", json={"status": "paused"}).status_code, 200)
        with self.sessions() as db:
            with self.assertRaises(ConflictError):
                connectors.start_sync(db, db.get(Connector, connector_id))
        self.assertEqual(self.client.patch(f"{PREFIX}/connectors/{connector_id}", json={"status": "active"}).json()["status"], "active")
        self.source.joinpath("a.md").unlink()
        with self.assertRaises(BadRequestError):
            connectors.resolve_path(str(self.temp / "gone"))

    def test_stale_running_sync_is_closed_on_startup(self):
        with self.sessions.begin() as db:
            db.add(Connector(id="conn-x", name="x", kb_id="kb", path=str(self.source)))
            db.add(SyncRun(id="sync-x", connector_id="conn-x", status="running"))
        with self.sessions() as db:
            self.assertEqual(connectors.close_stale_runs(db), 1)
            self.assertEqual(db.get(SyncRun, "sync-x").status, "failed")
