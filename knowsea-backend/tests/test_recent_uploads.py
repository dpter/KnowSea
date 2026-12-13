"""最近上传记录测试：按上传时间倒序、真实大小、最新任务状态、权限过滤。"""
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.auth import hash_password
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.models import Document, IngestJob, KnowledgeBase, User
from app.main import app

PREFIX = "/api/v1"


class RecentUploadsTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'recent.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

        base = datetime(2026, 12, 1, 9, 0, 0)
        with self.sessions.begin() as db:
            db.add_all([KnowledgeBase(id="kb-a", name="客服库"), KnowledgeBase(id="kb-b", name="设备库")])
            db.add_all([
                # 故意让物理顺序（id 顺序）与时间顺序相反，并让 updated_at 与 created_at 相反
                Document(id="doc-old", kb_id="kb-a", title="老的.pdf", status="ready",
                         security_level="内部", source_uri="a", content_hash="h-old",
                         file_size=1234, created_at=base, updated_at=base + timedelta(days=9)),
                Document(id="doc-new", kb_id="kb-a", title="新的.pdf", status="ready",
                         security_level="内部", source_uri="b", content_hash="h-new",
                         file_size=9876543, created_at=base + timedelta(days=5),
                         updated_at=base + timedelta(days=5)),
                Document(id="doc-other", kb_id="kb-b", title="别的.pdf", status="uploaded",
                         security_level="机密", source_uri="c", content_hash="h-other",
                         file_size=42, created_at=base + timedelta(days=2),
                         updated_at=base + timedelta(days=2)),
            ])
            db.add_all([
                IngestJob(id="job-old-1", document_id="doc-old", status="failed", stage="parsing",
                          attempt=0, created_at=base, error_code="PARSING_FAILED"),
                IngestJob(id="job-old-2", document_id="doc-old", status="success", stage="ready",
                          attempt=1, created_at=base + timedelta(days=8)),
                IngestJob(id="job-new-1", document_id="doc-new", status="failed", stage="indexing",
                          attempt=0, created_at=base + timedelta(days=5), error_code="INDEX_INCOMPLETE"),
            ])
            db.add_all([
                User(id="usr-admin", username="admin", password_hash=hash_password("admin"),
                     role="admin", kb_ids=[], security_levels=[], is_active=True),
                User(id="usr-op", username="operator", password_hash=hash_password("operator123"),
                     role="user", kb_ids=["kb-a"], security_levels=["内部"], is_active=True),
            ])

        self.enterContext(patch.multiple(settings, auth_enabled=True, auth_token_secret="t",
                                         vector_store="keyword"))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def get(self, token, **query):
        return self.client.get(f"{PREFIX}/documents/recent",
                               headers={"Authorization": f"Bearer {token}"}, params=query)

    def token(self, username="admin", password="admin"):
        response = self.client.post(f"{PREFIX}/auth/login",
                                    json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def test_ordered_by_upload_time_not_id_or_update_time(self):
        rows = self.get(self.token()).json()
        # 上传时间：new=12-06、other=12-03、old=12-01；与 id 顺序和 updated_at 顺序都不同
        self.assertEqual([r["id"] for r in rows], ["doc-new", "doc-other", "doc-old"])
        old = next(r for r in rows if r["id"] == "doc-old")
        self.assertTrue(old["updated_at"].startswith("2026-12-10"))
        self.assertTrue(old["created_at"].startswith("2026-12-01"))

    def test_file_size_and_kb_name_are_real(self):
        rows = {r["id"]: r for r in self.get(self.token()).json()}
        self.assertEqual(rows["doc-new"]["file_size"], 9876543)
        self.assertEqual(rows["doc-new"]["kb_name"], "客服库")

    def test_latest_job_status_wins(self):
        rows = {r["id"]: r for r in self.get(self.token()).json()}
        self.assertEqual(rows["doc-old"]["job_status"], "success")
        self.assertEqual(rows["doc-old"]["job_id"], "job-old-2")
        self.assertIsNone(rows["doc-old"]["job_error_code"])
        self.assertEqual(rows["doc-new"]["job_status"], "failed")
        self.assertEqual(rows["doc-new"]["job_error_code"], "INDEX_INCOMPLETE")

    def test_document_without_job_returns_null_job_fields(self):
        rows = {r["id"]: r for r in self.get(self.token()).json()}
        self.assertIsNone(rows["doc-other"]["job_id"])
        self.assertEqual(rows["doc-other"]["job_attempt"], 0)

    def test_kb_filter(self):
        rows = self.get(self.token(), kb_id="kb-b").json()
        self.assertEqual([r["id"] for r in rows], ["doc-other"])

    def test_operator_sees_only_own_kb_and_level(self):
        rows = self.get(self.token("operator", "operator123")).json()
        self.assertEqual({r["id"] for r in rows}, {"doc-old", "doc-new"})

    def test_operator_cannot_query_other_kb(self):
        response = self.get(self.token("operator", "operator123"), kb_id="kb-b")
        self.assertEqual(response.status_code, 403)

    def test_limit_is_applied(self):
        rows = self.get(self.token(), limit=2).json()
        self.assertEqual(len(rows), 2)

    def test_anonymous_is_rejected(self):
        self.assertEqual(self.client.get(f"{PREFIX}/documents/recent").status_code, 401)

    def test_timestamps_carry_utc_marker(self):
        rows = self.get(self.token()).json()
        for row in rows:
            self.assertTrue(row["created_at"].endswith("Z"), row["created_at"])
            self.assertTrue(row["updated_at"].endswith("Z"), row["updated_at"])

    def test_json_response_marks_utc_and_leaves_plain_text_alone(self):
        from app.core.timeutils import UTCJSONResponse

        response = UTCJSONResponse(content={
            "time": "2026-12-13T05:35:00",
            "nested": ["2026-12-13 05:35:00.123456"],
            "text": "文档里写着 2026-12-13T05:35:00 这句",
            "marked": "2026-12-13T05:35:00Z",
        })
        body = response.body.decode("utf-8")
        self.assertIn('"time":"2026-12-13T05:35:00Z"', body)
        self.assertIn('2026-12-13 05:35:00.123456Z', body)
        self.assertIn("文档里写着 2026-12-13T05:35:00 这句", body)
        self.assertNotIn("05:35:00ZZ", body)
