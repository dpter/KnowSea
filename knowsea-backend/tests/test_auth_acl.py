"""鉴权与权限裁剪测试：验证越权内容不会进入候选集。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")
os.environ["AUTH_ENABLED"] = "true"
os.environ.setdefault("AUTH_TOKEN_SECRET", "test-secret")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.auth import hash_password
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.models import Chunk, Document, KnowledgeBase, User
from app.main import app

PREFIX = "/api/v1"


class AuthAclTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'acl.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

        with self.sessions.begin() as db:
            db.add_all([
                KnowledgeBase(id="kb-faq", name="客服库"),
                KnowledgeBase(id="kb-secret", name="机密库"),
            ])
            db.add_all([
                Document(id="doc-faq", kb_id="kb-faq", title="客服手册", status="ready",
                         security_level="内部", department="客服部", source_uri="a", content_hash="h1"),
                Document(id="doc-secret", kb_id="kb-secret", title="机密手册", status="ready",
                         security_level="机密", department="总经办", source_uri="b", content_hash="h2"),
            ])
            db.add_all([
                Chunk(id="ck-faq", document_id="doc-faq", kb_id="kb-faq", content="工单超时30分钟升级",
                      search_text="工单超时30分钟升级", vector_status="ready", block_order=0,
                      block_type="text"),
                Chunk(id="ck-secret", document_id="doc-secret", kb_id="kb-secret",
                      content="董事会决议：并购方案", search_text="董事会决议：并购方案",
                      vector_status="ready", block_order=0, block_type="text"),
            ])
            db.add_all([
                User(id="usr-admin", username="admin", password_hash=hash_password("admin"),
                     role="admin", kb_ids=[], security_levels=[], is_active=True),
                User(id="usr-op", username="operator", password_hash=hash_password("operator123"),
                     role="user", kb_ids=["kb-faq"], security_levels=["公开", "内部"], is_active=True),
            ])

        self.enterContext(patch.multiple(settings, vector_store="keyword", auth_enabled=True,
                                         auth_token_secret="test-secret"))
        self.enterContext(patch("app.services.retrieval.rerank_docs",
                                side_effect=lambda query, rows: (rows, False)))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def login(self, username, password):
        response = self.client.post(f"{PREFIX}/auth/login",
                                    json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def search(self, token, kb_ids, query="工单超时"):
        return self.client.post(f"{PREFIX}/retrieval/search",
                                json={"query": query, "knowledge_base_ids": kb_ids},
                                headers=self.headers(token))

    def test_anonymous_is_rejected(self):
        response = self.client.post(f"{PREFIX}/retrieval/search", json={"query": "工单"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")

    def test_wrong_password_and_forged_token_rejected(self):
        bad = self.client.post(f"{PREFIX}/auth/login",
                               json={"username": "admin", "password": "nope"})
        self.assertEqual(bad.status_code, 401)
        forged = self.client.post(f"{PREFIX}/retrieval/search", json={"query": "工单"},
                                  headers={"Authorization": "Bearer abc.def"})
        self.assertEqual(forged.status_code, 401)

    def test_operator_cannot_reach_other_knowledge_base(self):
        token = self.login("operator", "operator123")
        # 直接请求越权知识库：检索阶段就要拦住，不能靠前端过滤
        denied = self.search(token, ["kb-secret"], query="董事会决议")
        self.assertEqual(denied.status_code, 200, denied.text)
        self.assertEqual(denied.json()["total"], 0)
        self.assertEqual(denied.json()["chunks"], [])

        allowed = self.search(token, ["kb-faq"])
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual([c["chunk_id"] for c in allowed.json()["chunks"]], ["ck-faq"])

    def test_operator_cannot_read_secret_document_or_chunks(self):
        token = self.login("operator", "operator123")
        self.assertEqual(self.client.get(f"{PREFIX}/documents/doc-secret",
                                         headers=self.headers(token)).status_code, 403)
        self.assertEqual(self.client.get(f"{PREFIX}/documents/doc-secret/chunks",
                                         headers=self.headers(token)).status_code, 403)
        self.assertEqual(self.client.get(f"{PREFIX}/knowledge-bases/kb-secret",
                                         headers=self.headers(token)).status_code, 403)

    def test_admin_sees_everything(self):
        token = self.login("admin", "admin")
        response = self.search(token, ["kb-secret"], query="董事会决议")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([c["chunk_id"] for c in response.json()["chunks"]], ["ck-secret"])

    def test_operator_cannot_create_knowledge_base(self):
        token = self.login("operator", "operator123")
        response = self.client.post(f"{PREFIX}/knowledge-bases", json={"name": "新库"},
                                    headers=self.headers(token))
        self.assertEqual(response.status_code, 403)

    def test_kb_list_is_filtered_by_scope(self):
        token = self.login("operator", "operator123")
        response = self.client.get(f"{PREFIX}/knowledge-bases", headers=self.headers(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([k["id"] for k in response.json()["items"]], ["kb-faq"])
