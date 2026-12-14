"""反馈闭环、本地目录连接器、Office 文档入库测试。"""
import io
import os
import threading
from datetime import datetime, timezone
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
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError
from app.db.base import Base, get_db
from app.db.ingest_schema import upgrade_ingest_schema
from app.db.models import (
    ChatMessage, ChatSession, Chunk, Connector, Document, EvaluationCase, EvaluationSet,
    Feedback, IngestJob, KnowledgeBase, RetrievalConfig, SyncRun,
)
from app.import_process.source import supported_suffixes
from app.integrations.parsers.office import OfficeParser
from app.main import app
from app.services import connectors, evaluation_jobs, retrieval_config
from app.services.query_understanding import QueryPlan
from app.schemas.retrieval import SearchResponse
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


class WorkbenchTests(Fixture):
    def test_missing_metrics_zero_and_daily_cutoff(self):
        clock = self.enterContext(patch("app.api.workbench.datetime"))
        clock.now.return_value = datetime(2026, 12, 14, 1, tzinfo=timezone.utc)
        url = f"{PREFIX}/workbench/overview"
        empty = self.client.get(url).json()
        self.assertEqual(empty["data"]["今日问答量"], 0)
        for key in ("平均置信度", "平均响应时延", "问答满意度", "今日模型成本"):
            self.assertIsNone(empty["data"][key])
        self.assertNotIn("检索命中率", empty["data"])
        self.assertEqual([d["count"] for d in empty["daily_qa"]], [0] * 7)
        with self.sessions.begin() as db:
            db.add(ChatSession(id="session"))
            for idx, stamp in enumerate(["2026-12-07 15:59:59", "2026-12-13 15:59:59", "2026-12-13 16:00:00"]):
                db.add(ChatMessage(id=str(idx), session_id="session", role="assistant", content="回答",
                                   created_at=datetime.fromisoformat(stamp), confidence=0.8, latency_ms=0))
            db.add(ChatMessage(id="u", session_id="session", role="user", content="提问",
                               created_at=datetime(2026, 12, 14), latency_ms=1000))
            db.add(Feedback(id="fb", question="提问", feedback_type="dislike"))
        body = self.client.get(url).json()
        self.assertEqual([d["count"] for d in body["daily_qa"]], [0, 0, 0, 0, 0, 1, 1])
        self.assertEqual(body["daily_qa"][-1], {"date": "2026-12-14", "count": 1})
        data = body["data"]
        self.assertEqual((data["今日问答量"], data["平均置信度"], data["平均响应时延"], data["问答满意度"]),
                         (1, 80, 0, 0))


class ConfigFlowTests(Fixture):
    def test_saved_config_agrees_with_preview_chat_and_queued_evaluation(self):
        with self.sessions.begin() as db:
            db.add(EvaluationCase(id="example", set_id="set", question="题目"))
        search = self.enterContext(patch("app.services.retrieval.retriever.search",
            return_value=SearchResponse(query="问题", mode="hybrid", total=0, chunks=[], took_ms=1)))
        self.enterContext(patch("app.services.chat.understand", return_value=QueryPlan("问题", "问题")))
        url = f"{PREFIX}/retrieval/config"
        for depth, overrides in [
            ("fast", {}), ("fast", {"rerank_enabled": True, "threshold": 0.2}),
            ("deep", {}), ("deep", {"threshold": 0, "rerank_enabled": False, "top_k": 6}),
            ("standard", {}), ("standard", {"rerank_enabled": False, "recall_depth": 30}),
        ]:
            saved = self.client.put(url, json={"kb_id": "kb", "depth": depth, **overrides}).json()
            expected = {**retrieval_config.DEPTH_PRESETS[depth], **overrides}
            self.assertEqual(saved, {"kb_id": "kb", "kb_name": "制度库", "configured": True,
                                     "depth": depth, **expected})
            self.assertEqual(self.client.get(url).json(), [saved])
            self.client.post(url + "/preview", json={"kb_id": "kb", "depth": depth, "query": "问题"}).raise_for_status()
            preview = search.call_args.args[1]
            self.client.post(f"{PREFIX}/chat/completions", json={"knowledge_base_ids": ["kb"],
                                                               "question": "问题"}).raise_for_status()
            chat_request = search.call_args.args[1]
            snapshot = self.client.post(f"{PREFIX}/evaluation-sets/runs", json={"set_id": "set",
                                        "config_snapshot": {"depth": depth}}).json()["config_snapshot"]
            for key in ("top_k", "recall_depth", "threshold", "rerank_enabled"):
                self.assertEqual((getattr(preview, key), getattr(chat_request, key), snapshot[key]),
                                 (expected[key],) * 3)

    def test_legacy_fast_draft_and_frozen_evaluation(self):
        with self.sessions.begin() as db:
            db.add(RetrievalConfig(id="old", kb_id="kb", depth="fast"))
            db.add(EvaluationCase(id="case", set_id="set", question="问题"))
        url = f"{PREFIX}/retrieval/config"
        self.assertFalse(self.client.get(url).json()[0]["rerank_enabled"])
        self.enterContext(patch.object(evaluation_jobs, "SessionLocal", self.sessions))
        self.enterContext(patch("app.services.evaluation.llm_available", return_value=False))
        self.enterContext(patch("app.services.query_understanding.llm_available", return_value=False))
        search = self.enterContext(patch("app.services.retrieval.retriever.search",
            return_value=SearchResponse(query="问题", mode="hybrid", total=0, chunks=[], took_ms=1)))
        self.client.put(url, json={"kb_id": "kb", "depth": "deep", "top_k": 7, "threshold": 0}).raise_for_status()
        self.client.post(url + "/preview", json={"kb_id": "kb", "depth": "fast", "query": "问题"}).raise_for_status()
        preview = search.call_args.args[1]
        self.assertEqual((preview.top_k, preview.recall_depth, preview.rerank_enabled), (5, 12, False))
        runs = f"{PREFIX}/evaluation-sets/runs"
        queued = self.client.post(runs, json={"set_id": "set", "config_snapshot": {"rerank_enabled": False}}).json()
        self.client.put(url, json={"kb_id": "kb", "depth": "standard"}).raise_for_status()
        self.assertEqual(evaluation_jobs._claim_next(), queued["id"])
        evaluation_jobs._execute(queued["id"], threading.Event())
        result = self.client.get(f"{runs}/{queued['id']}/status").json()
        self.assertEqual(result["status"], "completed")
        effective = result["config_snapshot"]["effective"]
        self.assertEqual(effective, {"depth": "deep", **retrieval_config.DEPTH_PRESETS["deep"],
                                     "top_k": 7, "threshold": 0, "rerank_enabled": False})
        self.assertEqual(search.call_count, 2)
        for key in retrieval_config.SEARCH_FIELDS:
            self.assertEqual(getattr(search.call_args.args[1], key), effective[key])

    def test_list_queries_are_constant(self):
        with self.sessions.begin() as db:
            db.add_all(KnowledgeBase(id=f"kb{i}", name=f"KB{i}") for i in range(99))
        queries = []
        event.listen(self.engine, "before_cursor_execute", lambda c, p, sql, *args: queries.append(sql))
        self.assertEqual(len(self.client.get(f"{PREFIX}/retrieval/config").json()), 100)
        self.assertEqual(sum(sql.startswith("SELECT") for sql in queries), 1)


class HistoryUpgradeTests(Fixture):
    def test_upgrade_preserves_messages_allows_new_turn_and_feedback(self):
        with self.sessions.begin() as db:
            db.add(ChatSession(id="history", kb_id="kb"))
            db.add_all([ChatMessage(id="z", session_id="history", role="user", content="历史问题"),
                        ChatMessage(id="a", session_id="history", role="assistant", content="历史回答")])
        with self.engine.begin() as db:
            for table, column in [("chat_sessions", "last_turn"), ("chat_messages", "turn_no"),
                                  ("chat_messages", "kb_id"), ("feedbacks", "message_id"), ("feedbacks", "correction")]:
                db.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
            db.exec_driver_sql("UPDATE chat_messages SET created_at='2025-01-01 00:00:00'")
        upgrade_ingest_schema(self.engine)
        upgrade_ingest_schema(self.engine)
        base = f"{PREFIX}/chat"
        plan = self.enterContext(patch("app.services.chat.understand", return_value=QueryPlan("追问", "追问")))
        self.enterContext(patch("app.services.retrieval.retriever.search",
            return_value=SearchResponse(query="追问", mode="hybrid", total=0, chunks=[], took_ms=1)))
        reply = self.client.post(base + "/completions", json={"question": "追问", "session_id": "history"}).json()
        self.assertEqual([m["content"] for m in plan.call_args.args[1]], ["历史问题", "历史回答"])
        history = self.client.get(base + "/sessions/history/messages").json()
        self.assertEqual([m["id"] for m in history], ["z", "a", reply["user_message_id"], reply["assistant_message_id"]])
        self.assertEqual([m["kb_id"] for m in history], ["kb", "kb", None, None])
        res = self.client.post(base + "/feedback", json={"session_id": "history", "message_id": "a",
                               "question": "历史问题", "feedback_type": "correct", "correction": "修正"})
        self.assertEqual(res.status_code, 201, res.text)
        with self.sessions() as db:
            fb = db.get(Feedback, res.json()["id"])
            self.assertEqual((fb.answer, fb.correction, fb.kb_id), ("历史回答", "修正", "kb"))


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
            "issue_type": "资料过期", "backflow": "evalset", "set_id": "set", "resolution": "已确认应为 500 元",
            "expected_answer": "是 500 元。"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["status"], body["backflow_target"]), ("backflowed", "evalset"))
        self.assertEqual(body["started_jobs"], [])
        with self.sessions() as db:
            case = db.get(EvaluationCase, body["eval_case_id"])
            self.assertEqual(case.question, "差旅住宿标准是多少？")
            self.assertEqual(case.expected_answer, "是 500 元。")
            self.assertEqual(case.expected_docs, ["doc"])
            self.assertEqual(case.tags, ["来自反馈", "correct", "资料过期"])
            listed = self.client.get(f"{PREFIX}/chat/feedback", params={"status": "backflowed"}).json()
        self.assertEqual([f["id"] for f in listed], ["fb-wrong"])

    def test_correction_needs_confirmed_answer_unless_refusal(self):
        path = f"{PREFIX}/chat/feedback/fb-wrong"
        payload = {"backflow": "evalset", "set_id": "set"}
        for blank in (None, "  "):
            r = self.client.patch(path, json={**payload, "expected_answer": blank})
            self.assertEqual(r.status_code, 400)
        r = self.client.patch(path, json={**payload, "should_refuse": True})
        self.assertEqual(r.status_code, 200)
        with self.sessions() as db:
            case = db.get(EvaluationCase, r.json()["eval_case_id"])
            self.assertIsNone(case.expected_answer)
            self.assertEqual(case.expected_docs, [])

    def test_conversation_to_feedback_and_backflow(self):
        self.enterContext(patch.multiple(settings, vector_store="keyword", min_confidence=0.0,
                                         retrieval_min_quality=0.0))
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        self.enterContext(patch("app.services.retrieval.rerank_docs", side_effect=lambda q, rows: (rows, False)))
        self.enterContext(patch("app.services.chat.llm_available", return_value=True))
        model = self.enterContext(patch("app.services.chat.resolve")).return_value
        model.model = "test"
        self.enterContext(patch("app.services.chat.complete_with_info", return_value=("300 元[1]", model, 1)))
        understand = self.enterContext(patch("app.services.chat.understand", side_effect=lambda q, h: QueryPlan(q, q)))
        base = f"{PREFIX}/chat"
        question = "住宿标准是多少？"
        body = {"question": question, "knowledge_base_ids": ["kb"]}
        first = self.client.post(base + "/completions", json=body).json()
        sid = first["session_id"]
        second = self.client.post(base + "/completions", json={**body, "session_id": sid,
                                 "question": "住宿标准有例外吗？", "with_citations": False}).json()
        self.assertEqual(second["citations"], [])
        self.assertEqual([m["role"] for m in understand.call_args.args[1]], ["user", "assistant"])
        path = f"{base}/sessions/{sid}/messages"
        messages = self.client.get(path).json()
        self.assertEqual([m["id"] for m in messages], [turn[k] for turn in (first, second)
                         for k in ("user_message_id", "assistant_message_id")])
        self.assertTrue(all(m["created_at"] for m in messages))
        payload = {"question": question, "session_id": sid, "message_id": first["assistant_message_id"],
                   "feedback_type": "correct", "correction": "500 元"}
        invalid = self.client.post(base + "/feedback", json={**payload, "message_id": first["user_message_id"]})
        self.assertEqual(invalid.status_code, 400)
        res = self.client.post(base + "/feedback", json=payload)
        self.assertEqual(res.status_code, 201, res.text)
        fid = res.json()["id"]
        with self.sessions.begin() as db:
            row = db.get(Feedback, fid)
            self.assertEqual((row.answer, row.correction, row.message_id), ("300 元[1]", "500 元", messages[1]["id"]))
            self.assertEqual(row.citations[0]["document_id"], "doc")
            db.delete(db.get(Chunk, "c1"))  # 切片重建后也能按文档回流
        self.assertEqual(self.client.get(path).json()[1]["feedback"], "correct")
        # 另一条纠错转成评测题：以服务器原问题、原引用和复核人明确确认的答案为准。
        another = self.client.post(base + "/feedback", json={**payload, "question": "错误问题", "answer": "错误文本"})
        case_res = self.client.patch(f"{base}/feedback/{another.json()['id']}", json={
            "backflow": "evalset", "set_id": "set", "expected_answer": "核定为 500 元"})
        self.assertEqual(case_res.status_code, 200, case_res.text)
        with self.sessions() as db:
            case = db.get(EvaluationCase, case_res.json()["eval_case_id"])
            self.assertEqual((case.question, case.expected_answer, case.expected_docs),
                             (question, "核定为 500 元", ["doc"]))
        res = self.client.patch(f"{base}/feedback/{fid}", json={"backflow": "document"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["started_jobs"][0]["document_id"], "doc")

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

    def test_busy_document_does_not_mark_feedback_as_backflowed(self):
        with self.sessions.begin() as db:
            db.get(Document, "doc").active_job_id = "busy"
        response = self.client.patch(f"{PREFIX}/chat/feedback/fb-open", json={"backflow": "document"})
        self.assertEqual(response.status_code, 409)
        with self.sessions() as db:
            feedback = db.get(Feedback, "fb-open")
            self.assertEqual((feedback.status, feedback.backflow_target), ("pending", None))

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
        self.assertEqual(sorted(d.status for d in versions), ["ready", "reprocessing"])  # 发布前旧版仍可用

    def test_switch_only_on_success_and_can_restore_original_content(self):
        from app.db.publication import published_chunk
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        self.enterContext(patch.multiple(settings, minio_endpoint="", context_enrichment_enabled=False))
        cid = self.create(recursive=False).json()["id"]
        path = self.source / "a.md"
        original = path.read_bytes()

        def run_pending():
            with self.sessions() as db:
                doc = db.scalars(select(Document).where(Document.active_job_id.isnot(None))).one()
            process_document(doc.active_job_id, doc.id)
            return doc.id

        def published():
            with self.sessions() as db:
                return set(db.scalars(select(Chunk.document_id).join(Document).where(published_chunk())))

        self.sync(cid)
        first = run_pending()
        path.write_bytes(b"\xff\xfe")
        self.sync(cid)
        self.assertEqual(published(), {first})
        broken = run_pending()
        self.assertEqual(published(), {first})
        self.sync(cid)
        self.assertEqual(run_pending(), broken)
        path.write_bytes(original)
        self.assertEqual(self.sync(cid).unchanged, 1)
        self.assertEqual(self.client.post(f"{PREFIX}/documents/{broken}/retry").status_code, 409)
        self.assertEqual(published(), {first})
        path.write_text("修订后的条款。", encoding="utf-8")
        self.sync(cid)
        self.assertEqual(published(), {first})
        # 索引核对失败也不能让上一版下线；重试同一份文件后再切换。
        with patch("app.import_process.main_graph.ImportRun.index", lambda self, state: {"indexed": 0}):
            failed_index = run_pending()
        self.assertEqual(published(), {first})
        self.sync(cid)
        second = run_pending()
        self.assertEqual(failed_index, second)
        self.assertEqual(published(), {second})
        stale = self.client.post(f"{PREFIX}/documents/{broken}/retry")
        self.assertEqual(stale.status_code, 409)
        path.write_bytes(original)
        self.sync(cid)
        self.assertEqual(published(), {second})
        self.assertEqual(run_pending(), first)
        self.assertEqual(published(), {first})
        self.assertEqual(self.sync(cid).unchanged, 1)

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
