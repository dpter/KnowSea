"""解析与图片链路测试：结构化解析不再整篇放弃、表格转 Markdown、图片可取回。"""
import io
import json
import os
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.auth import hash_password
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.models import Chunk, Document, KnowledgeBase, User
from app.integrations.parsers.mineru import MinerUParser
from app.integrations.parsers.stub import markdown_blocks
from app.main import app
from app.schemas.retrieval import RetrievedChunk
from app.services.chat import _build_context
from app.services.tables import extract_image_refs, html_table_to_markdown, normalize_table

PREFIX = "/api/v1"

TABLE_HTML = (
    '<table><tr><td>问题</td><td>原因</td></tr>'
    '<tr><td rowspan="2">不转印<img src="images/a.jpg"/></td><td>温度太低</td></tr>'
    '<tr><td>纸张污脏</td></tr></table>'
)


class TableConversionTests(TestCase):
    def test_html_table_becomes_markdown_with_header(self):
        md = html_table_to_markdown(TABLE_HTML)
        self.assertIsNotNone(md)
        lines = md.splitlines()
        self.assertEqual(lines[0], "| 问题 | 原因 |")
        self.assertTrue(lines[1].startswith("| --- |"))
        self.assertEqual(len(lines), 4)

    def test_rowspan_keeps_column_alignment(self):
        md = html_table_to_markdown(TABLE_HTML)
        rows = [line for line in md.splitlines()[2:]]
        # 跨行单元格只在起始行出现，其余行留空而不是错位
        self.assertIn("不转印", rows[0])
        self.assertTrue(rows[1].startswith("|  |"))

    def test_image_inside_cell_is_kept_as_reference(self):
        self.assertEqual(extract_image_refs(TABLE_HTML), ["images/a.jpg"])
        self.assertIn("![](images/a.jpg)", html_table_to_markdown(TABLE_HTML))

    def test_non_table_html_falls_back_to_text_without_tags(self):
        content, converted = normalize_table("<div>普通<b>段落</b></div>")
        self.assertFalse(converted)
        self.assertEqual(content, "普通 段落")
        self.assertNotIn("<", content)


class StructuredParsingTests(TestCase):
    def items(self):
        return [
            {"type": "text", "text_level": 1, "text": "第1章 故障排查", "page_idx": 0},
            {"type": "table", "table_body": TABLE_HTML, "page_idx": 1},
            {"type": "image", "img_path": "images/b.jpg", "image_caption": ["图2"], "page_idx": 2},
            {"type": "page_number", "text": "12", "page_idx": 2},
            {"type": "header", "text": "某品牌说明书", "page_idx": 2},
            {"type": "footer", "text": "第 3 页", "page_idx": 2},
        ]

    def test_chrome_types_no_longer_abort_whole_document(self):
        # 回归：页码/页眉曾让 _structured_blocks 返回空，整篇退回 Markdown，页码与类型全丢
        blocks = MinerUParser._structured_blocks(self.items())
        self.assertEqual(len(blocks), 2)
        self.assertEqual([b.block_type for b in blocks], ["table", "image"])

    def test_page_numbers_and_types_are_preserved(self):
        blocks = MinerUParser._structured_blocks(self.items())
        self.assertEqual([b.page_no for b in blocks], [2, 3])
        self.assertEqual(blocks[0].section_path, "第1章 故障排查")

    def test_table_block_is_markdown_not_html(self):
        block = MinerUParser._structured_blocks(self.items())[0]
        self.assertNotIn("<table", block.content)
        self.assertIn("| 问题 | 原因 |", block.content)
        self.assertEqual(block.all_image_refs(), ["images/a.jpg"])

    def test_unknown_type_with_text_is_kept(self):
        items = [{"type": "brand_new_type", "text": "未知类型但有文字", "page_idx": 0}]
        blocks = MinerUParser._structured_blocks(items)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].content, "未知类型但有文字")

    def test_unknown_type_without_text_is_skipped(self):
        self.assertEqual(MinerUParser._structured_blocks([{"type": "mystery"}]), [])

    def test_markdown_fallback_detects_html_table(self):
        text = f"# 排查\n\n{TABLE_HTML}\n\n结尾段落"
        blocks = markdown_blocks(text)
        tables = [b for b in blocks if b.block_type == "table"]
        self.assertEqual(len(tables), 1)
        self.assertNotIn("<table", tables[0].content)
        self.assertEqual(tables[0].all_image_refs(), ["images/a.jpg"])


class ImageEndpointTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'img.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id="kb", name="库"))
            db.add(Document(id="doc-1", kb_id="kb", title="手册.pdf", status="ready",
                            security_level="内部", source_uri="a", content_hash="h1"))
            db.add(Chunk(id="ck-1", document_id="doc-1", kb_id="kb", content="正文",
                         vector_status="ready", block_order=0, block_type="text",
                         image_refs=[{"ref": "images/a.jpg", "name": "abc123-a.jpg",
                                      "object_uri": "bucket/images/a.jpg"}]))
            db.add_all([
                User(id="usr-admin", username="admin", password_hash=hash_password("admin"),
                     role="admin", kb_ids=[], security_levels=[], is_active=True),
                User(id="usr-op", username="operator", password_hash=hash_password("operator123"),
                     role="user", kb_ids=["kb"], security_levels=["公开"], is_active=True),
            ])
        self.enterContext(patch.multiple(settings, auth_enabled=True, auth_token_secret="t",
                                         minio_endpoint="mock", vector_store="keyword"))
        self.enterContext(patch("app.services.retrieval.rerank_docs",
                                side_effect=lambda query, rows: (rows, False)))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def token(self, username, password):
        return self.client.post(f"{PREFIX}/auth/login",
                                json={"username": username, "password": password}).json()["token"]

    def test_image_is_served_to_authorized_user(self):
        with patch("app.api.knowledge.read_object_from_minio", return_value=b"\xff\xd8\xff"):
            response = self.client.get(f"{PREFIX}/documents/doc-1/images/abc123-a.jpg",
                                       headers={"Authorization": f"Bearer {self.token('admin', 'admin')}"})
        self.assertEqual(response.status_code, 200)
        # 内容类型按原始扩展名推断，避免把 jpg 当成 png 返回
        self.assertEqual(response.headers["content-type"], "image/jpeg")

    def test_image_accepts_token_in_query_for_img_tag(self):
        token = self.token("admin", "admin")
        with patch("app.api.knowledge.read_object_from_minio", return_value=b"png"):
            response = self.client.get(f"{PREFIX}/documents/doc-1/images/abc123-a.jpg?token={token}")
        self.assertEqual(response.status_code, 200)

    def test_unknown_image_name_is_404(self):
        response = self.client.get(f"{PREFIX}/documents/doc-1/images/other.jpg",
                                   headers={"Authorization": f"Bearer {self.token('admin', 'admin')}"})
        self.assertEqual(response.status_code, 404)

    def test_security_level_blocks_image(self):
        token = self.token("operator", "operator123")
        response = self.client.get(f"{PREFIX}/documents/doc-1/images/abc123-a.jpg",
                                   headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 403)

    def test_anonymous_cannot_read_image(self):
        self.assertEqual(self.client.get(f"{PREFIX}/documents/doc-1/images/abc123-a.jpg").status_code, 401)


class ContextAssemblyTests(TestCase):
    def chunk(self, **kwargs):
        base = dict(chunk_id="c1", document_id="d1", document_title="手册.pdf", kb_id="kb",
                    content="正文内容", score=0.8)
        base.update(kwargs)
        return RetrievedChunk(**base)

    def test_retrieval_note_is_marked_as_machine_generated(self):
        with patch.object(settings, "prompt_injection_guard", False):
            context, _ = _build_context([self.chunk(retrieval_note="图像摘要：温度旋钮在左侧")])
        self.assertIn("机器生成", context)
        self.assertIn("温度旋钮在左侧", context)

    def test_image_count_is_announced_to_the_model(self):
        with patch.object(settings, "prompt_injection_guard", False):
            context, _ = _build_context([self.chunk(images=["/api/v1/documents/d1/images/a.jpg"])])
        self.assertIn("附 1 张图片", context)


class MinerUArchiveTests(TestCase):
    def test_images_are_read_even_when_enrichment_is_off(self):
        parser = MinerUParser(api_url="https://example.test")
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("result/content_list.json", json.dumps([
                {"type": "image", "img_path": "images/a.jpg", "page_idx": 0},
            ]))
            bundle.writestr("result/images/a.jpg", b"fake-jpeg-bytes")
            bundle.writestr("result/full.md", "fallback")
        response = httpx.Response(200, content=archive.getvalue())
        with patch.object(settings, "ingest_image_enrichment", False), \
             patch.object(settings, "ingest_image_store", True), \
             patch("app.integrations.parsers.mineru.httpx.stream") as stream:
            stream.return_value.__enter__.return_value = response
            result = parser._download_result("https://example.test/blob", "file")
        self.assertEqual(result.blocks[0].block_type, "image")
        self.assertEqual(result.images.get("images/a.jpg"), b"fake-jpeg-bytes")
