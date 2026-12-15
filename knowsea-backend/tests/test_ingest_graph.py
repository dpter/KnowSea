"""Run with python -m unittest discover -s tests (from knowsea-backend)."""
import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
import zipfile

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

from fastapi.testclient import TestClient
import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from pydantic import SecretStr
from sqlalchemy.orm import sessionmaker

from app.core.auth import AccessScope, hash_password
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.ingest_schema import upgrade_ingest_schema
from app.db.models import Chunk, Document, IngestJob, KnowledgeBase, User
from app.db.publication import published_chunk
from app.import_process import tracing
from app.integrations.parsers.base import ParsedBlock, ParsedDocument
from app.integrations.parsers.mineru import MinerUParser
from app.integrations.vectorstores.base import ScoredChunk
from app.integrations.vectorstores.keyword import KeywordVectorStore
from app.integrations.vectorstores.milvus import MilvusVectorStore
from app.main import app
from app.services.chunking import chunk_blocks
from app.services.ingest import process_document

PREFIX = "/api/v1"


class IngestTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'test.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([KnowledgeBase(id="test", name="Test"), KnowledgeBase(id="other", name="Other")])
        self.patch_settings(upload_dir=str(Path(temp, "uploads")), vector_store="keyword", parser_backend="stub",
                            allowed_upload_exts=".pdf,.md,.txt", minio_endpoint="", ingest_image_enrichment=False,
                            embedding_dim=2, max_upload_files=12, max_upload_mb=1, max_upload_batch_mb=3,
                            # 入库链路测试不关心身份；鉴权行为在 test_auth_acl.py 里单独验证
                            auth_enabled=False)
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        self.enterContext(patch("app.services.retrieval.rerank_docs",
                                side_effect=lambda query, rows: (rows, False)))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)  # No lifespan: never initialize or seed the configured business database.
        self.addCleanup(self.client.close)

    def patch_settings(self, **kwargs):
        self.enterContext(patch.multiple(settings, **kwargs))

    def upload(self, *files, kb="test"):
        response = self.client.post(f"{PREFIX}/knowledge-bases/{kb}/documents/upload", files=[
            ("files", (name, content)) for name, content in files])
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def job(self, item):
        return self.client.get(f"{PREFIX}/jobs/{item['job_id']}").json()

    def chunks(self, doc):
        return self.client.get(f"{PREFIX}/documents/{doc}/chunks").json()

    def search(self, query):
        return self.client.post(f"{PREFIX}/retrieval/search", json={"query": query,
            "knowledge_base_ids": ["test"], "threshold": 0.0}).json()["chunks"]

    def langfuse_provider(self, respond):
        self.patch_settings(langfuse_enabled=True, langfuse_base_url="http://langfuse.test/",
                            langfuse_public_key="test-public", langfuse_secret_key=SecretStr("test-secret"),
                            langfuse_ca_file="")
        client_class = httpx.Client
        with patch.object(tracing.httpx, "Client", side_effect=lambda **kwargs: client_class(
            transport=httpx.MockTransport(respond), **kwargs,
        )) as make_client:
            provider = tracing._make_provider()
        self.addCleanup(provider.shutdown)
        self.assertFalse(make_client.call_args.kwargs["follow_redirects"])
        self.assertFalse(make_client.call_args.kwargs["trust_env"])
        self.enterContext(patch.object(tracing, "_tracer", return_value=provider.get_tracer("test")))
        return provider

    def test_langfuse_graph_traces_include_only_safe_metadata(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200)

        provider = self.langfuse_provider(respond)
        good = self.upload(("private-filename.md", b"# Test\n\nprivate-body"))["items"][0]
        bad = self.upload(("bad-encoding.txt", b"\xff"))["items"][0]
        self.assertEqual(self.job(good)["status"], "success")
        self.assertEqual(self.job(bad)["status"], "failed")
        self.assertTrue(provider.force_flush())

        by_trace = {}
        for request in requests:
            self.assertEqual(str(request.url), "http://langfuse.test/api/public/otel/v1/traces")
            self.assertEqual(request.headers["authorization"], "Basic dGVzdC1wdWJsaWM6dGVzdC1zZWNyZXQ=")
            self.assertEqual(request.headers["content-type"], "application/x-protobuf")
            for secret in (b"private-filename", b"private-body", b"test-secret", b"bad-encoding.txt",
                           "必须使用 UTF-8".encode()):
                self.assertNotIn(secret, request.content)
            payload = ExportTraceServiceRequest.FromString(request.content)
            for resource in payload.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        self.assertFalse(span.events)
                        self.assertLessEqual(span.start_time_unix_nano, span.end_time_unix_nano)
                        by_trace.setdefault(span.trace_id, []).append(span)
        traces = {}
        for spans in by_trace.values():
            root = next(span for span in spans if not span.parent_span_id)
            for span in spans:
                if span is not root:
                    self.assertEqual(span.parent_span_id, root.span_id)
            metadata = {attr.key: attr.value.string_value for attr in root.attributes}
            traces[metadata["langfuse.trace.metadata.job_id"]] = {span.name: span for span in spans}
        self.assertEqual(set(traces[good["job_id"]]), {"knowsea.ingest", "entry", "parse_text", "split", "index", "publish"})
        failed = traces[bad["job_id"]]
        self.assertEqual(set(failed), {"knowsea.ingest", "entry", "parse_text"})
        self.assertEqual(failed["parse_text"].status.code, 2)
        self.assertEqual(failed["knowsea.ingest"].status.code, 2)

    def test_ingest_does_not_depend_on_langfuse_export(self):
        def respond(request):
            raise httpx.ConnectError("private-upstream-error", request=request)

        provider = self.langfuse_provider(respond)
        with self.assertLogs("knowsea.ingest.trace", level="WARNING") as logs:
            item = self.upload(("valid.md", b"# Test\n\nvalid body"))["items"][0]
            self.assertEqual(self.job(item)["status"], "success")
            provider.force_flush()
        self.assertIn("不影响入库", " ".join(logs.output))
        self.assertNotIn("private-upstream-error", " ".join(logs.output))

    def test_disabled_langfuse_does_not_initialize_tracer(self):
        self.patch_settings(langfuse_enabled=False)
        with patch.object(tracing, "_tracer") as tracer:
            item = self.upload(("valid.md", b"# Test\n\nvalid body"))["items"][0]
            self.assertEqual(self.job(item)["status"], "success")
        tracer.assert_not_called()

    def test_partial_batch_same_name_and_duplicate(self):
        result = self.upload(("same.md", b"# Setup\n\nalpha"), ("bad.docx", b"wrong"),
                             ("same.md", b"# Other\n\nbeta"), ("copy.md", b"# Setup\n\nalpha"))
        self.assertEqual([r["status"] for r in result["items"]], ["created", "rejected", "created", "duplicate"])
        a, _, b, copy = result["items"]
        self.assertNotEqual(a["document_id"], b["document_id"])
        self.assertEqual(a["document_id"], copy["document_id"])
        self.assertEqual(self.job(a)["status"], "success")
        self.assertEqual(self.job(b)["status"], "success")
        self.assertEqual(self.chunks(a["document_id"])[0]["section_path"], "Setup")
        self.assertIsNone(self.chunks(a["document_id"])[0]["page_no"])
        self.assertEqual(self.upload(("same.md", b"# Setup\n\nalpha"), kb="other")["created"], 1)

    def test_concurrent_uploads_agree_on_one_document(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda _: self.upload(("same.txt", b"only once"))["items"][0], range(2)))
        self.assertEqual({r["status"] for r in rows}, {"created", "duplicate"})
        self.assertEqual(len({r["document_id"] for r in rows}), 1)
        self.assertEqual(self.job(next(r for r in rows if r["status"] == "created"))["status"], "success")

    def test_format_capabilities_and_empty_or_invalid(self):
        response = self.client.get(f"{PREFIX}/knowledge-bases/upload-capabilities")
        self.assertEqual(response.json()["extensions"], [".md", ".txt"])
        response = self.upload(("empty.md", b"  \n"), ("bad.txt", b"\xff"), ("disabled.pdf", b"%PDF-1.7"))
        a, b, c = response["items"]
        self.assertEqual(self.job(a)["error_code"], "EMPTY_PARSE_RESULT")
        self.assertEqual(self.job(b)["error_code"], "INVALID_TEXT_ENCODING")
        self.assertEqual(c["error_code"], "FILE_TYPE_NOT_ALLOWED")

    def test_manually_registered_source_is_not_ingestible(self):
        response = self.client.post(f"{PREFIX}/knowledge-bases/test/documents", json={
            "kb_id": "test", "title": "manual.md", "source_uri": "manual.md"})
        doc = response.json()["id"]
        response = self.client.post(f"{PREFIX}/documents/{doc}/retry")
        self.assertEqual(response.json()["error"]["code"], "UNMANAGED_SOURCE")
        with self.sessions() as db:
            self.assertIsNone(db.scalar(select(IngestJob)))

    def test_one_active_job_and_one_execution(self):
        with patch("app.api.knowledge.process_document"):
            row = self.upload(("serial.txt", b"serialized"))["items"][0]
        doc, job = row["document_id"], row["job_id"]
        response = self.client.post(f"{PREFIX}/documents/{doc}/retry")
        self.assertEqual(response.status_code, 409)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: process_document(job, doc), range(2)))
        self.assertEqual(self.job(row)["status"], "success")
        self.assertEqual(len(self.chunks(doc)), 1)

    def test_partial_index_write_then_retry_preserves_old_version(self):
        row = self.upload(("published.txt", b"original anchor"))["items"][0]
        doc = row["document_id"]
        old_id = self.chunks(doc)[0]["id"]
        fake_store = Mock()
        source = b"reprocessed anchor"
        with self.sessions.begin() as db:
            record = db.get(Document, doc)
            Path(record.source_uri).write_bytes(source)
            record.content_hash = hashlib.sha256(source).hexdigest()
        self.patch_settings(vector_store="milvus")

        def failed_upsert(batch):
            # Milvus could acknowledge fewer rows than requested; the pending revision must be invisible.
            fake_store.search_routes.return_value = {"dense": [ScoredChunk(batch[0]["chunk_id"], 1.0)]}
            with self.sessions() as db:
                ids = [r.id for r in db.scalars(select(Chunk).join(Document).where(published_chunk()))]
            self.assertEqual(ids, [old_id])
            self.assertEqual(self.search("original")[0]["chunk_id"], old_id)
            return 0

        with patch("app.import_process.main_graph.get_vector_store", return_value=fake_store), \
                patch("app.import_process.main_graph.generate_embeddings",
                      return_value={"dense": [[0.5, 0.5]], "sparse": [{1: 0.5}]}), \
                patch("app.services.retrieval.get_vector_store", return_value=fake_store):
            fake_store.upsert.side_effect = failed_upsert
            response = self.client.post(f"{PREFIX}/documents/{doc}/retry")
            job_id = response.json()["id"]
            self.assertEqual(self.job({"job_id": job_id})["error_code"], "INDEX_INCOMPLETE")
            self.assertEqual(self.chunks(doc)[0]["id"], old_id)
            fake_store.delete_chunks.assert_called_once()
            fake_store.upsert.side_effect = lambda batch: len(batch)
            response = self.client.post(f"{PREFIX}/jobs/{job_id}/retry")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.job({"job_id": job_id})["status"], "success")
            self.assertNotEqual(self.chunks(doc)[0]["id"], old_id)
            self.assertEqual(self.search("reprocessed")[0]["content"], "reprocessed anchor")
            with self.sessions() as db:
                published = db.get(Chunk, self.chunks(doc)[0]["id"])
                self.assertEqual(published.vector_status, "ready")
                self.assertEqual(published.vector_id, published.id)
            fake_store.delete_chunks.assert_called_with([old_id])

    def test_mineru_wait_log_is_visible_while_running_and_failure_is_sanitized(self):
        self.patch_settings(parser_backend="mineru")
        with patch("app.api.knowledge.process_document"):
            row = self.upload(("test.pdf", b"%PDF-1.7 synthetic"))["items"][0]
        entered, release = Event(), Event()
        parser = MinerUParser(api_url="https://mineru.net/api/v4")

        def fail_after_wait(*_args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            raise RuntimeError("SENSITIVE_TEST_SIGNED_URL_OR_PROVIDER_OUTPUT")

        with patch("app.import_process.main_graph.get_parser", return_value=parser), \
             patch.object(parser, "_request_upload_url", return_value=("https://example.test/upload", "batch")), \
             patch.object(parser, "_upload_file"), \
             patch.object(parser, "_poll_result", side_effect=fail_after_wait), \
             ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(process_document, row["job_id"], row["document_id"])
            try:
                self.assertTrue(entered.wait(5))
                running = self.job(row)
                self.assertEqual(running["status"], "running")
                self.assertEqual(running["run_logs"][-1]["stage"], "parsing")
                self.assertIn("等待解析结果", running["run_logs"][-1]["message"])
            finally:
                release.set()
                future.result(timeout=5)
        failed = self.job(row)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["run_logs"][-1]["level"], "ERROR")
        self.assertIn("PARSING_FAILED", failed["run_logs"][-1]["message"])
        self.assertNotIn("SENSITIVE_TEST_SIGNED_URL_OR_PROVIDER_OUTPUT", json.dumps(failed))
        self.assertNotIn("example.test", json.dumps(failed))

    def test_latest_job_keeps_all_completed_stages_without_polling(self):
        row = self.upload(("audit.md", b"# Heading\n\nbody"))["items"][0]
        path = f"{PREFIX}/documents/{row['document_id']}/jobs/latest"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        job = response.json()
        self.assertEqual(job["id"], row["job_id"])
        self.assertEqual(job["status"], "success")
        history = job["stage_history"]
        self.assertEqual([event["stage"] for event in history], [
            "validating", "parsing", "chunking", "indexing", "publishing", "ready",
        ])
        offsets = [event["elapsed_ms"] for event in history]
        self.assertEqual(offsets, sorted(offsets))
        self.assertEqual(offsets[-1], job["duration_ms"])
        self.assertIn("1", history[-1]["detail"])
        self.assertEqual(job["run_logs"][-1]["stage"], "ready")
        self.assertIn("已发布 1 个切片", job["run_logs"][-1]["message"])
        self.assertTrue(any("切分完成" in line["message"] for line in job["run_logs"]))
        self.assertEqual(self.client.get(f"{PREFIX}/documents/missing/jobs/latest").status_code, 404)

    def test_failed_stage_and_queued_retry_have_distinct_history(self):
        row = self.upload(("bad.txt", b"\xff"))["items"][0]
        failed = self.job(row)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error_code"], "INVALID_TEXT_ENCODING")
        self.assertEqual([e["stage"] for e in failed["stage_history"]], ["validating", "parsing"])
        with patch("app.api.knowledge.process_document"):
            retry = self.client.post(f"{PREFIX}/jobs/{row['job_id']}/retry")
        self.assertEqual(retry.status_code, 200)
        latest = self.client.get(f"{PREFIX}/documents/{row['document_id']}/jobs/latest").json()
        self.assertEqual(latest["status"], "queued")
        self.assertEqual(latest["attempt"], 1)
        self.assertIsNone(latest["stage_history"])
        self.assertIsNone(latest["run_logs"])
        self.assertIsNone(latest["error_code"])

    def test_pdf_and_conditional_image_branch(self):
        self.patch_settings(parser_backend="mineru", ingest_image_enrichment=True)
        parsed = ParsedDocument(blocks=[ParsedBlock("figure", page_no=2, block_type="image", image_ref="fig.png")],
                                images={"fig.png": b"mock"})
        fake_parser = Mock()
        fake_parser.parse.return_value = parsed
        with patch("app.import_process.main_graph.get_parser", return_value=fake_parser), \
             patch("app.import_process.images.enrich_images", return_value=parsed) as enrich:
            row = self.upload(("real.pdf", b"%PDF-1.7 mock"))["items"][0]
            self.assertEqual(self.job(row)["status"], "success")
            self.assertIn("image_enrichment", [e["stage"] for e in self.job(row)["stage_history"]])
            enrich.assert_called_once()
            self.assertEqual(self.chunks(row["document_id"])[0]["page_no"], 2)
            self.assertEqual(self.upload(("fake.pdf", b"not pdf"))["items"][0]["error_code"], "INVALID_PDF")

    def test_image_only_block_attaches_to_previous_chunk(self):
        # 纯图片块没有可检索文字，不应变成一条只有哈希路径的废切片
        row = self.upload(("fig.md", "# 章节\n\n正文段落。\n\n![](images/a.jpg)\n"))["items"][0]
        chunks = self.chunks(row["document_id"])
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["content"], "正文段落。")
        self.assertNotIn("![](", chunks[0]["content"])

    def test_table_block_is_split_with_repeated_header(self):
        rows = "\n".join(f"| 故障{i} | 原因{i} |" for i in range(120))
        text = f"# 排查\n\n| 问题 | 原因 |\n| --- | --- |\n{rows}\n"
        row = self.upload(("table.md", text))["items"][0]
        chunks = self.chunks(row["document_id"])
        tables = [c for c in chunks if c["block_type"] == "table"]
        self.assertGreater(len(tables), 1)
        # 每个分片都要带表头，否则切开后就不知道每列是什么
        for chunk in tables:
            self.assertTrue(chunk["content"].startswith("| 问题 | 原因 |"))
            self.assertLessEqual(len(chunk["content"]), settings.chunk_max_chars)

    def test_restores_original_from_object_store(self):
        self.patch_settings(minio_endpoint="mock")
        with patch("app.import_process.main_graph.upload_file_to_minio", return_value="bucket/obj"):
            row = self.upload(("restore.txt", b"from backup"))["items"][0]
        doc = row["document_id"]
        with self.sessions() as db:
            path = Path(db.get(Document, doc).source_uri)
        path.unlink()
        client = Mock()
        client.get_object.return_value.stream.return_value = [b"from backup"]
        with patch("app.import_process.source.get_minio_client", return_value=client):
            response = self.client.post(f"{PREFIX}/documents/{doc}/retry")
            self.assertEqual(self.job({"job_id": response.json()["id"]})["status"], "success")
        client.get_object.assert_called_once_with("bucket", "obj")
        self.assertEqual(path.read_bytes(), b"from backup")


class ComponentTests(TestCase):
    def test_upgrade_twice_without_replacing_legacy_rows(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as db:
            db.exec_driver_sql("CREATE TABLE documents (id TEXT PRIMARY KEY, kb_id TEXT, content_hash TEXT)")
            db.exec_driver_sql("CREATE TABLE chunks (id TEXT PRIMARY KEY)")
            db.exec_driver_sql("CREATE TABLE ingest_jobs (id TEXT PRIMARY KEY)")
            db.exec_driver_sql("INSERT INTO ingest_jobs (id) VALUES ('legacy')")
            db.exec_driver_sql("INSERT INTO documents VALUES ('a','kb','same'),('b','kb','same')")
        upgrade_ingest_schema(engine)
        upgrade_ingest_schema(engine)
        self.assertIn("block_type", {c["name"] for c in inspect(engine).get_columns("chunks")})
        with engine.begin() as db:
            self.assertEqual(db.exec_driver_sql("SELECT COUNT(*) FROM documents").scalar(), 2)
            self.assertEqual(db.exec_driver_sql("SELECT id, stage_history, run_logs FROM ingest_jobs").one(), ("legacy", None, None))
            with self.assertRaises(IntegrityError):
                db.exec_driver_sql("INSERT INTO documents (id,kb_id,managed_hash) VALUES ('c','kb','x'),('d','kb','x')")

    def test_mineru_structured_result_and_markdown_fallback(self):
        parser = MinerUParser(api_url="https://example.test")
        items = [{"type": "text", "text_level": 1, "text": "Section", "page_idx": 0},
                 {"type": "table", "table_body": "<table><tr><td>42</td></tr></table>", "page_idx": 2}]
        for entries, page in ((items, 3), ({"unknown": []}, None)):
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("result/content_list.json", json.dumps(entries))
                bundle.writestr("result/full.md", "# Section\n\nfallback")
            response = httpx.Response(200, content=archive.getvalue())
            with patch("app.integrations.parsers.mineru.httpx.stream") as stream:
                stream.return_value.__enter__.return_value = response
                result = parser._download_result("https://example.test/blob", "file")
            self.assertEqual(result.blocks[0].page_no, page)
            self.assertEqual(result.blocks[0].section_path, "Section")
            self.assertEqual(result.blocks[0].block_type, "table" if page else "text")

    def test_mineru_cloud_cdn_is_result_only_and_exact(self):
        cloud = MinerUParser(api_url="https://mineru.net/api/v4")
        custom = MinerUParser(api_url="https://example.test/api/v4")
        cdn = "cdn-mineru.openxlab.org.cn"
        with patch.object(settings, "mineru_blob_hosts", ""):
            cloud._blob_url(f"https://{cdn}/result.zip", result_download=True)
            for parser, url, result_download in (
                (cloud, f"https://{cdn}/original.pdf", False),
                (custom, f"https://{cdn}/result.zip", True),
                (cloud, f"https://other.{cdn}/result.zip", True),
                (cloud, f"https://{cdn}:444/result.zip", True),
                (cloud, f"http://{cdn}/result.zip", True),
            ):
                with self.subTest(url=url, result_download=result_download):
                    with self.assertRaises(ValueError):
                        parser._blob_url(url, result_download=result_download)
        with patch.object(settings, "mineru_blob_hosts", "blob.example.test"):
            cloud._blob_url("https://blob.example.test/result.zip", result_download=True)
            with self.assertRaises(ValueError):
                cloud._blob_url(f"https://{cdn}/result.zip", result_download=True)

    def test_hard_text_limit_and_table_header(self):
        with patch.multiple(settings, chunk_max_chars=35, chunk_min_chars=20):
            table = "| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |"
            chunks = chunk_blocks([ParsedBlock("x" * 100), ParsedBlock(table, block_type="table")])
        self.assertTrue(all(len(c.content) <= 35 for c in chunks if c.block_type == "text"))
        tables = [c for c in chunks if c.block_type == "table"]
        self.assertEqual(len(tables), 2)
        self.assertTrue(all(c.content.startswith("| a | b |") for c in tables))

    def test_milvus_reports_server_acknowledgement(self):
        store = MilvusVectorStore()
        store._client = Mock()
        store._client.has_collection.return_value = True
        store._client.describe_collection.return_value = {
            "fields": [{"name": "chunk_id"}, {"name": "kb_id"}, {"name": "dense_vector"}],
        }
        store._client.upsert.return_value = {"upsert_count": 0}
        self.assertEqual(store.upsert([{"chunk_id": "ck", "kb_id": "kb", "dense_vector": [1.0]}]), 0)

    def test_milvus_writes_sparse_and_fuses_two_routes(self):
        store = MilvusVectorStore()
        store._client = Mock()
        store._client.has_collection.return_value = True
        store._client.describe_collection.return_value = {
            "fields": [{"name": "chunk_id"}, {"name": "kb_id"},
                       {"name": "dense_vector"}, {"name": "sparse_vector"}],
        }
        store._client.upsert.return_value = {"upsert_count": 1}
        written = store.upsert([{"chunk_id": "ck", "kb_id": "kb", "dense_vector": [1.0],
                                 "sparse_vector": {3: 0.5}}])
        self.assertEqual(written, 1)
        row = store._client.upsert.call_args.kwargs["data"][0]
        self.assertEqual(row["sparse_vector"], {3: 0.5})

        store._client.search.side_effect = [
            [[{"entity": {"chunk_id": "ck-dense"}, "distance": 0.8}]],
            [[{"entity": {"chunk_id": "ck-sparse"}, "distance": 12.0}]],
        ]
        with patch("app.integrations.vectorstores.milvus.generate_query_embedding",
                   return_value={"dense": [0.1, 0.2], "sparse": {7: 0.9}}):
            routes = store.search_routes(db=Mock(), query="q", top_k=5, kb_ids=["kb"])
        self.assertEqual(set(routes), {"dense", "sparse"})
        self.assertEqual(routes["dense"][0].chunk_id, "ck-dense")
        self.assertEqual(routes["sparse"][0].chunk_id, "ck-sparse")
        # 稀疏路必须带 kb_id 过滤，避免越权召回
        self.assertIn("kb_id in", store._client.search.call_args.kwargs["filter"])

    def test_mineru_poll_stops_on_repeated_server_errors(self):
        parser = MinerUParser(poll_interval=1, poll_timeout=1)
        client = Mock()
        client.get.return_value = httpx.Response(503)
        with patch("app.integrations.parsers.mineru.time.monotonic", side_effect=[0, 0, 1, 1]), \
             patch("app.integrations.parsers.mineru.time.sleep"):
            with self.assertRaises(TimeoutError):
                parser._poll_result(client, "batch")
        client.get.assert_called_once()


class ChunkManagementTests(TestCase):
    def setUp(self):
        from app.api.deps import current_scope
        from app.db.base import get_db

        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'chunks.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([
                User(id="u-admin", username="admin", password_hash=hash_password("admin"),
                     role="admin", kb_ids=[], security_levels=[], is_active=True),
                User(id="u-op", username="operator", password_hash=hash_password("operator123"),
                     role="user", kb_ids=["kb-a"], security_levels=[], is_active=True),
            ])
            for i, kb_id in enumerate(["kb-a", "kb-b"]):
                db.add(KnowledgeBase(id=kb_id, name=f"库{i}", status="active"))
                db.add(Document(id=f"d-{kb_id}", kb_id=kb_id, title=f"{kb_id}.md",
                                status="ready", content_hash=f"h-{kb_id}"))
                db.add(Chunk(id=f"c-{kb_id}", document_id=f"d-{kb_id}", kb_id=kb_id,
                             content=f"{kb_id} 的切片内容", quality_score=0.8,
                             hit_count=1, vector_status="ready", tags=[]))
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_db: _yield_session(self.sessions),
            current_scope: lambda: AccessScope(username="admin", role="admin", is_admin=True),
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_stats_and_list_include_real_chunks(self):
        stats = self.client.get(f"{PREFIX}/documents/chunks/stats").json()
        self.assertEqual(stats["total"], 2)
        items = self.client.get(f"{PREFIX}/documents/chunks").json()
        self.assertEqual(items["total"], 2)
        self.assertTrue(all("document_title" in row for row in items["items"]))

    def test_keyword_filter(self):
        items = self.client.get(f"{PREFIX}/documents/chunks", params={"keyword": "kb-b"}).json()
        self.assertEqual(items["total"], 1)


def _yield_session(sessions):
    def inner():
        with sessions() as db:
            yield db
    return inner


class DocumentManagementTests(TestCase):
    def setUp(self):
        from app.api.deps import current_scope
        from app.db.base import get_db

        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'docs.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id="kb-a", name="库A", status="active"))
            db.add(KnowledgeBase(id="kb-b", name="库B", status="active"))
            db.add(Document(id="d-a", kb_id="kb-a", title="文档A", status="ready",
                            security_level="内部", department="客服部", version="V1.0",
                            chunk_count=10, valid_to="2027-01-01"))
            db.add(Document(id="d-b", kb_id="kb-b", title="文档B", status="expired",
                            security_level="机密", department="技术部", version="V2.0",
                            chunk_count=5, valid_to="2020-01-01"))
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_db: _yield_session(self.sessions),
            current_scope: lambda: AccessScope(username="admin", role="admin", is_admin=True),
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_list_and_stats(self):
        rows = self.client.get(f"{PREFIX}/documents/manage").json()
        self.assertEqual(rows["total"], 2)
        self.assertTrue(all("kb_name" in row for row in rows["items"]))
        stats = self.client.get(f"{PREFIX}/documents/manage/stats").json()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["ready"], 1)
        self.assertEqual(stats["total_chunks"], 15)

    def test_filter_by_status_and_keyword(self):
        rows = self.client.get(f"{PREFIX}/documents/manage", params={"status": "expired"}).json()
        self.assertEqual(rows["total"], 1)
        rows = self.client.get(f"{PREFIX}/documents/manage", params={"keyword": "文档A"}).json()
        self.assertEqual(rows["total"], 1)


class JobCenterTests(TestCase):
    def setUp(self):
        from app.api.deps import current_scope
        from app.db.base import get_db

        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'jobs.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id="kb-a", name="库A", status="active"))
            db.add(KnowledgeBase(id="kb-b", name="库B", status="active"))
            for i, (kb, source, status) in enumerate([
                ("kb-a", "upload", "success"), ("kb-a", "connector", "failed"),
                ("kb-b", "upload", "running"),
            ]):
                db.add(Document(id=f"d{i}", kb_id=kb, title=f"文档{i}", status="ready",
                                source_type=source))
                db.add(IngestJob(id=f"j{i}", document_id=f"d{i}", source_type=source,
                                 stage="ready" if status == "success" else "parsing",
                                 status=status, operator="admin", duration_ms=1000 * (i + 1)))
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_db: _yield_session(self.sessions),
            current_scope: lambda: AccessScope(username="admin", role="admin", is_admin=True),
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_list_stats_and_filters(self):
        rows = self.client.get(f"{PREFIX}/jobs/list").json()
        self.assertEqual(rows["total"], 3)
        self.assertTrue(all("document_title" in row and "kb_name" in row for row in rows["items"]))
        stats = self.client.get(f"{PREFIX}/jobs/stats").json()
        self.assertEqual(stats["upload"], 2)
        self.assertEqual(stats["connector"], 1)
        self.assertEqual(stats["failed"], 1)

        connector = self.client.get(f"{PREFIX}/jobs/list", params={"source_type": "connector"}).json()
        self.assertEqual(connector["total"], 1)
        failed = self.client.get(f"{PREFIX}/jobs/list", params={"status": "failed"}).json()
        self.assertEqual(failed["total"], 1)
        by_kb = self.client.get(f"{PREFIX}/jobs/list", params={"kb_id": "kb-b"}).json()
        self.assertEqual(by_kb["total"], 1)

    def test_enqueue_inherits_source_type(self):
        from app.services.ingest import enqueue
        from app.db.models import Document
        with self.sessions() as db:
            doc = Document(id="new-doc", kb_id="kb-a", title="业务系统文档",
                           status="ready", source_type="connector")
            db.add(doc)
            db.commit()
            job = enqueue(db, doc, "system")
            self.assertEqual(job.source_type, "connector")


class FailureStatsTests(TestCase):
    def setUp(self):
        from app.api.deps import current_scope
        from app.db.base import get_db

        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'fail.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id="kb-a", name="库A", status="active"))
            db.add(Document(id="d1", kb_id="kb-a", title="文档1", status="failed"))
            for i, (code, status) in enumerate([
                ("EMBEDDING_INCOMPLETE", "failed"), ("PARSER_SECTION_EMPTY", "failed"),
                ("EMBEDDING_INCOMPLETE", "success"),
            ]):
                db.add(IngestJob(id=f"j{i}", document_id="d1", source_type="upload",
                                 status=status, error_code=code,
                                 stage="embedding", operator="admin", attempt=i))
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_db: _yield_session(self.sessions),
            current_scope: lambda: AccessScope(username="admin", role="admin", is_admin=True),
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_failure_stats_classify_codes(self):
        stats = self.client.get(f"{PREFIX}/jobs/failure-stats").json()
        self.assertEqual(stats["failed"], 2)
        self.assertEqual(stats["retryable"], 1)
        self.assertEqual(stats["manual"], 1)
        codes = {c["code"]: c for c in stats["by_code"]}
        self.assertEqual(codes["EMBEDDING_INCOMPLETE"]["action"], "retry")
        self.assertEqual(codes["PARSER_SECTION_EMPTY"]["action"], "manual")
