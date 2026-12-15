"""从原有业务表升级，走完整的认证和知识授权 API，模型调用使用本地替身。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.auth import hash_password
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.models import (
    Chunk,
    Document,
    KnowledgeBase,
    MessageOrigin,
    ResourceGrant,
    User,
)
from app.main import app
from app.services.access import bootstrap
from app.services.chat import Generation
from app.services.query_understanding import QueryPlan


class DirectoryIntegration(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.uploads = str(Path(tmp, "uploads"))
        engine = create_engine("sqlite:///" + Path(tmp, "org.db").as_posix())
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False, autoflush=False)
        password = hash_password("test-only")
        with self.sessions.begin() as db:
            db.add_all(
                [
                    User(id="a", username="a", password_hash=password, role="admin"),
                    User(
                        id="b",
                        username="b",
                        password_hash=password,
                        department="部门",
                        kb_ids=["kb"],
                        security_levels=["公开", "内部"],
                    ),
                    KnowledgeBase(id="kb", name="内部资料", visibility="全公司"),
                    KnowledgeBase(id="other", name="其他"),
                    Document(id="doc", title="手册", kb_id="kb", security_level="内部", status="ready"),
                    Chunk(
                        id="chunk",
                        document_id="doc",
                        kb_id="kb",
                        content="工单超时规则",
                        search_text="工单超时规则",
                        vector_status="ready",
                        block_order=0,
                        block_type="text",
                    ),
                ]
            )
        with self.sessions() as db:
            bootstrap(db)
            bootstrap(db)
        self.enterContext(
            patch.multiple(settings, vector_store="keyword", auth_enabled=True, auth_token_secret="test-only")
        )
        self.enterContext(
            patch("app.services.retrieval.rerank_docs", side_effect=lambda q, rows: (rows, False))
        )

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.tokens = {}
        for user in ("a", "b"):
            self.tokens[user] = self.call(
                "POST", "/auth/login", body={"username": user, "password": "test-only"}, who=None
            )["token"]

    def call(self, method, path, body=None, who="a", status=200):
        headers = {"Authorization": "Bearer " + self.tokens[who]} if who else {}
        res = self.client.request(method, "/api/v1" + path, headers=headers, json=body)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def grant(self, key, tier, kb="kb", **extras):
        return self.call("PUT", "/access/grants/" + kb, dict(principal=key, tier=tier, **extras))["id"]

    def test_upgrade_does_not_seed_public_or_reintroduce_revoked_rights(self):
        self.assertEqual(self.call("GET", "/auth/me")["kb_ids"], [])
        self.call("GET", "/documents/doc", status=403)
        self.assertEqual(self.call("GET", "/documents/doc", who="b")["title"], "手册")
        self.call("PATCH", "/documents/doc", {"title": "新标题"}, who="b", status=403)
        self.call("GET", "/access/catalog", who="b", status=403)
        self.call("GET", "/access/events", who="b", status=403)
        rows = self.call("GET", "/access/grants/kb")
        self.assertEqual(len(rows), 1)
        self.call("DELETE", "/access/grants/" + rows[0]["id"])
        with self.sessions() as db:
            bootstrap(db)
            self.assertIsNone(db.scalar(select(ResourceGrant)))
        self.assertEqual(self.call("GET", "/auth/me", who="b")["kb_ids"], [])
        self.assertEqual(self.call("GET", "/access/events?action=grant")["total"], 1)

    def test_org_group_role_and_expiration(self):
        parent = self.call("POST", "/access/nodes", dict(kind="org", name="分公司", code="BR"))["id"]
        child = self.call(
            "POST", "/access/nodes", dict(kind="org", name="项目部", code="PR", parent_id=parent)
        )["id"]
        self.call(
            "POST",
            "/access/nodes",
            dict(id=parent, kind="org", name="分公司", code="BR", parent_id=child),
            status=400,
        )
        role = self.call("POST", "/access/roles", dict(name="录入", permissions=["read", "edit"]))["id"]
        group = self.call(
            "POST", "/access/nodes", dict(kind="group", name="协作", code="G", roles=[role], members=["b"])
        )["id"]
        body = dict(id="b", username="b", display_name="员工", main=child, groups=[group], roles=["member"])
        self.call("POST", "/access/users", body)
        self.grant("tree:" + parent, "edit", "other")
        self.grant("group:" + group, "edit")
        self.call("PATCH", "/documents/doc", {"title": "新手册"}, who="b")
        self.assertEqual(set(self.call("GET", "/auth/me", who="b")["kb_ids"]), {"kb", "other"})
        self.grant("user:b", "deny", "other")
        self.assertFalse(self.call("GET", "/access/explain?user_id=b&kb_id=other")["allowed"])
        self.grant("user:b", "deny", "other", valid_to="2000-01-01")
        self.assertTrue(self.call("GET", "/access/explain?user_id=b&kb_id=other")["allowed"])
        self.call("POST", "/access/users", {**body, "main": "root", "groups": []})
        self.assertEqual(self.call("GET", "/auth/me", who="b")["kb_ids"], ["kb"])
        self.call("PATCH", "/documents/doc", {"title": "x"}, who="b", status=403)
        self.call("POST", "/access/users", {**body, "active": False})
        self.call("GET", "/auth/me", who="b", status=401)
        self.call("POST", "/access/users", body)
        self.call("GET", "/auth/me", who="b", status=401)

    def test_document_policy_and_ownership(self):
        self.grant("user:a", "owner")
        self.call("PUT", "/access/documents/doc", dict(principals=["user:a"]))
        self.call("GET", "/documents/doc", who="b", status=403)
        self.assertEqual(self.call("GET", "/knowledge-bases/kb/documents", who="b")["total"], 0)
        self.assertEqual(self.call("POST", "/retrieval/search", {"query": "工单"}, "b")["total"], 0)
        self.assertFalse(self.call("GET", "/access/explain?kb_id=kb&document_id=doc&user_id=b")["allowed"])
        self.call("PUT", "/access/documents/doc", dict(principals=None))
        self.assertEqual(self.call("GET", "/documents/doc", who="b")["title"], "手册")
        self.call("POST", "/knowledge-bases", {"name": "新库", "id": "new"}, status=201)
        self.assertIn("owner", self.call("GET", "/auth/me")["resources"]["new"])
        self.assertEqual(self.call("GET", "/access/grants/new")[0]["principal"], "user:a")

    def test_ask_only_source_tracking_and_revocation(self):
        g = self.grant("user:b", "ask")
        self.call("GET", "/documents/doc", who="b", status=403)
        self.assertEqual(self.call("POST", "/retrieval/search", {"query": "工单"}, "b")["total"], 0)
        with (
            patch("app.services.chat.understand", return_value=QueryPlan("工单", "工单")),
            patch(
                "app.services.chat.answer_from_chunks",
                side_effect=lambda q, cs: Generation("处理结果[1]", False, None, cs, "test"),
            ),
        ):
            answer = self.call(
                "POST", "/chat/completions", {"question": "工单", "with_citations": False}, "b"
            )
        self.assertEqual(answer["retrieved"], [])
        self.assertEqual(answer["trace"], [])
        with self.sessions() as db:
            self.assertEqual(db.get(MessageOrigin, answer["assistant_message_id"]).document_ids, ["doc"])
        url = "/chat/sessions/" + answer["session_id"] + "/messages"
        self.assertEqual(self.call("GET", url, who="b")[-1]["content"], "处理结果[1]")
        self.call("GET", url, status=403)
        self.call("DELETE", "/access/grants/" + g)
        self.assertNotIn("处理结果", str(self.call("GET", url, who="b")))
        with patch("app.services.chat.understand", return_value=QueryPlan("续问", "续问")) as understand:
            self.call(
                "POST", "/chat/completions", {"question": "续问", "session_id": answer["session_id"]}, "b"
            )
            self.assertEqual(understand.call_args.args[1], [])

    def test_published_view_and_expired_document(self):
        self.grant("all", "ask", valid_to="2000-01-01")
        self.assertEqual(self.call("GET", "/knowledge-bases", who="b")["items"][0]["visibility"], "指定范围")
        self.grant("all", "ask")
        self.assertEqual(self.call("GET", "/knowledge-bases/kb", who="b")["visibility"], "企业内部公开")
        with self.sessions.begin() as db:
            db.get(Document, "doc").valid_to = "2000-01-01"
        self.call("GET", "/documents/doc/chunks", who="b", status=403)
        self.assertEqual(
            self.call("GET", "/knowledge-bases/kb/documents?published_only=true", who="b")["total"], 0
        )
        self.assertEqual(
            self.call("POST", "/retrieval/search", {"query": "工单", "filters": {"valid_only": False}}, "b")[
                "total"
            ],
            0,
        )

    def test_ask_only_never_falls_back_to_passage(self):
        self.grant("user:b", "ask")
        with (
            patch("app.services.chat.understand", return_value=QueryPlan("工单", "工单")),
            patch(
                "app.services.chat.answer_from_chunks",
                side_effect=lambda q, cs: Generation("原文回放", False, None, cs, "fallback-echo"),
            ),
        ):
            answer = self.call("POST", "/chat/completions", {"question": "工单"}, "b")
        self.assertTrue(answer["refused"])
        self.assertNotIn("原文回放", str(answer))

    def test_task_rechecks_after_grant_removed(self):
        from app.core.errors import ForbiddenError
        from app.services.access import authorize_task, bind_task, resolve

        g = self.grant("user:a", "edit")
        with self.sessions.begin() as db:
            bind_task(db, "test-job", resolve(db, db.get(User, "a")), "edit")
        with self.sessions() as db:
            authorize_task(db, "test-job", db.get(Document, "doc"))
        self.call("DELETE", "/access/grants/" + g)
        with self.sessions() as db, self.assertRaises(ForbiddenError):
            authorize_task(db, "test-job", db.get(Document, "doc"))

    def test_milvus_both_routes_receive_same_exclusions(self):
        from unittest.mock import MagicMock

        from app.integrations.vectorstores import MilvusVectorStore
        from app.integrations.vectorstores.base import ScoredChunk

        store = MilvusVectorStore()
        store._client = MagicMock()
        with self.sessions.begin() as db:
            db.add(Document(id="other-doc", title="受限", kb_id="kb", security_level="机密", status="ready"))
            db.add(
                Chunk(
                    id="blocked",
                    document_id="other-doc",
                    kb_id="kb",
                    content="不应返回",
                    search_text="不应返回",
                    vector_status="ready",
                    block_order=0,
                    block_type="text",
                )
            )
        with (
            patch("app.services.retrieval.get_vector_store", return_value=store),
            patch(
                "app.integrations.vectorstores.milvus.generate_query_embedding",
                return_value={"dense": [1.0], "sparse": {0: 1.0}},
            ),
            patch.object(settings, "milvus_hybrid", True),
            patch.object(store, "_ensure_collection", return_value=True),
            patch.object(
                store, "_search_field", return_value=[ScoredChunk("blocked", 1.0), ScoredChunk("chunk", 0.99)]
            ) as search,
        ):
            result = self.call("POST", "/retrieval/search", {"query": "工单"}, "b")
        self.assertEqual(search.call_count, 2)
        for call in search.call_args_list:
            self.assertIn('chunk_id not in ["blocked"]', call.kwargs["filt"])
        self.assertEqual([c["chunk_id"] for c in result["chunks"]], ["chunk"])

    def test_milvus_excludes_retired_unversioned_and_staged_chunks_before_search(self):
        from app.integrations.vectorstores import MilvusVectorStore
        from app.integrations.vectorstores.base import ScoredChunk

        with self.sessions.begin() as db:
            db.get(Document, "doc").active_revision = "live"
            db.get(Chunk, "chunk").ingest_revision = "live"
            for ident, revision, state in (
                ("old", "previous", "ready"),
                ("legacy", None, "ready"),
                ("staged", "live", "pending"),
            ):
                db.add(Chunk(id=ident, document_id="doc", kb_id="kb", content="工单",
                             ingest_revision=revision, vector_status=state))
        store = MilvusVectorStore()
        with (
            patch("app.services.retrieval.get_vector_store", return_value=store),
            patch.object(store, "search_routes", return_value={"dense": [ScoredChunk("chunk", 1.0)]}) as search,
        ):
            result = self.call("POST", "/retrieval/search", {"query": "工单"}, "b")
        self.assertCountEqual(search.call_args.kwargs["excluded_chunks"], ["old", "legacy", "staged"])
        self.assertEqual([c["chunk_id"] for c in result["chunks"]], ["chunk"])

    def test_published_lists_counts_and_restricted_policy(self):
        with self.sessions.begin() as db:
            db.add(Document(id="draft", title="草稿", kb_id="kb", security_level="公开", status="uploaded"))
            db.add(
                Chunk(
                    id="old",
                    document_id="doc",
                    kb_id="kb",
                    content="旧版",
                    search_text="旧版",
                    vector_status="ready",
                    block_order=0,
                    block_type="text",
                    ingest_revision="previous",
                )
            )

        def totals(expected):
            for path in (
                "/documents/manage",
                "/documents/manage/stats",
                "/documents/chunks",
                "/documents/chunks/stats",
                "/knowledge-bases/kb/documents",
            ):
                self.assertEqual(self.call("GET", path, who="b")["total"], expected, path)
            row = self.call("GET", "/knowledge-bases?include_counts=true", who="b")["items"][0]
            self.assertEqual((row["document_count"], row["published_chunk_count"]), (expected, expected))

        totals(1)
        self.grant("user:a", "owner")
        self.call("PUT", "/access/documents/doc", dict(principals=["user:a"]))
        self.call("PUT", "/access/documents/doc", dict(security_level="公开"))
        totals(0)
        self.call("PUT", "/access/documents/doc", dict(principals=None))
        totals(1)
        self.call("PATCH", "/knowledge-bases/kb", dict(status="archived"))
        totals(0)

    def test_feedback_to_eval_enforces_source_after_change(self):
        from threading import Event

        from app.services import evaluation_jobs

        self.grant("user:a", "owner")
        self.call(
            "POST",
            "/access/users",
            dict(id="b", username="b", display_name="复核员", main="root", roles=["reviewer"]),
        )
        with (
            patch("app.services.chat.understand", return_value=QueryPlan("工单", "工单")),
            patch(
                "app.services.chat.answer_from_chunks",
                side_effect=lambda q, cs: Generation("处理结果", False, None, cs, "test"),
            ),
        ):
            reply = self.call("POST", "/chat/completions", dict(question="工单", with_citations=False), "b")
        item = self.call(
            "POST",
            "/chat/feedback",
            dict(
                question="工单",
                feedback_type="dislike",
                session_id=reply["session_id"],
                message_id=reply["assistant_message_id"],
            ),
            "b",
            201,
        )
        self.assertEqual(self.call("GET", "/chat/feedback", who="b")[0]["kb_id"], "kb")
        group = self.call("POST", "/evaluation-sets", dict(name="回归", kb_ids=["kb"]), "b", 201)["id"]
        self.call("PATCH", "/chat/feedback/" + item["id"], dict(backflow="evalset", set_id=group), "b")
        url = "/evaluation-sets/" + group + "/cases"
        self.assertEqual(len(self.call("GET", url, who="b")), 1)
        request = dict(set_id=group, config_snapshot={"evaluation_mode": "retrieval"})
        run = self.call("POST", "/evaluation-sets/runs", request, "b", 202)["id"]
        with patch.object(evaluation_jobs, "SessionLocal", self.sessions):
            self.assertEqual(evaluation_jobs._claim_next(), run)
            evaluation_jobs._execute(run, Event())
        report = "/evaluation-sets/runs/" + run
        self.assertEqual(self.call("GET", report, who="b")["details"][0]["document_ids"], ["doc"])
        self.call("PUT", "/access/documents/doc", dict(principals=["user:a"]))
        self.assertEqual(self.call("GET", url, who="b"), [])
        self.assertEqual(self.call("GET", "/chat/feedback/stats", who="b")["total"], 0)
        self.call("POST", "/evaluation-sets/runs", request, "b", 403)
        self.call("GET", report, who="b", status=403)

    def test_new_user_and_custom_role_changes(self):
        role = self.call("POST", "/access/roles", dict(name="仅处理反馈", permissions=["review"]))["id"]
        body = dict(
            username="new-user",
            display_name="新同事",
            password="local-test-only",
            main="root",
            roles=[role],
            employee_no="E001",
        )
        uid = self.call("POST", "/access/users", body)["id"]
        self.call("POST", "/access/users", body, status=409)
        self.call("POST", "/access/roles", dict(name="无效角色", permissions=["invalid"]), status=400)
        self.grant("user:" + uid, "read")
        self.tokens["new"] = self.call(
            "POST", "/auth/login", dict(username=body["username"], password=body["password"]), who=None
        )["token"]
        self.assertEqual(self.call("GET", "/auth/me", who="new")["resources"]["kb"], ["review"])
        self.call("GET", "/documents/doc", who="new", status=403)
        self.call("POST", "/access/roles", dict(id=role, name="资料查阅", permissions=["read"]))
        self.assertEqual(self.call("GET", "/documents/doc", who="new")["id"], "doc")
        profile = next(u for u in self.call("GET", "/access/catalog")["users"] if u["id"] == uid)
        self.assertNotIn("password_hash", profile)
        profile.pop("nodes")
        self.call("POST", "/access/users", dict(**profile, password="new-local-password"))
        self.call("GET", "/auth/me", who="new", status=401)

    def test_production_bootstrap_creates_one_admin_and_never_resets_password(self):
        from pydantic import SecretStr

        from app.core.auth import verify_password
        from app.main import initialize_directory
        from app.services.access import resolve

        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with (
            sessionmaker(engine, autoflush=False)() as db,
            patch.multiple(settings, app_env="prod", bootstrap_admin_password=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "BOOTSTRAP_ADMIN_PASSWORD"):
                initialize_directory(db)
            settings.bootstrap_admin_password = SecretStr("temporary-test-only")
            initialize_directory(db)
            settings.bootstrap_admin_password = SecretStr("another-test-only")
            initialize_directory(db)
            admin = db.scalars(select(User)).one()
            self.assertTrue(verify_password("temporary-test-only", admin.password_hash))
            self.assertEqual(resolve(db, admin).extra["roles"], ["super"])
            self.assertIsNone(db.scalar(select(KnowledgeBase)))

    def test_directory_operator_cannot_reset_privileged_group_member(self):
        self.call(
            "POST",
            "/access/users",
            dict(id="b", username="b", display_name="组织管理员", main="root", roles=["system"]),
        )
        body = dict(username="model-user", display_name="模型管理人员", password="test-password", main="root")
        uid = self.call("POST", "/access/users", body)["id"]
        group = self.call(
            "POST",
            "/access/nodes",
            dict(kind="group", name="模型组", code="models", roles=["model"], members=[uid]),
        )["id"]
        self.call("POST", "/access/users", dict(**body, id=uid, groups=[group]), "b", 403)
        self.call("POST", "/access/users", dict(**body, id=uid, groups=[]), "b", 403)

    def test_travel_question_distinguishes_clarification_from_missing_evidence(self):
        """同为 refused，缺条件应追问，无依据不能给出金额或引用。"""
        vague = "差旅标准怎么样？"
        ask = "请说明出差城市和出差事由。"
        with (
            patch.object(settings, "query_understanding_enabled", True),
            patch("app.services.query_understanding.llm_available", return_value=True),
            patch("app.services.query_understanding.complete_json", return_value={"clarify": ask}),
            patch("app.services.chat.retriever.search") as search,
        ):
            result = self.call("POST", "/chat/completions", {"question": vague}, "b")
            search.assert_not_called()
        self.assertTrue(result["refused"])
        self.assertEqual(result["refuse_reason"], "问题需要澄清")
        self.assertIn(ask, result["answer"])
        self.assertEqual(result["citations"], [])

        with patch.object(settings, "query_understanding_enabled", False):
            result = self.call("POST", "/chat/completions", {
                "question": "乙市培训住宿上限是多少？", "knowledge_base_ids": ["kb"],
            }, "b")
        self.assertTrue(result["refused"])
        self.assertEqual(result["refuse_reason"], "未检索到资料")
        self.assertNotRegex(result["answer"], r"[0-9]+元")
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["retrieved"], [])

    def test_travel_policy_search_follows_publication_and_withdrawal(self):
        """K01 开发基线：同名制度换版后，员工检索只返回当前标准，撤回不复活旧版。"""
        self.grant("user:a", "owner")
        self.enterContext(
            patch.multiple(
                settings,
                upload_dir=self.uploads,
                parser_backend="stub",
                allowed_upload_exts=".txt",
                minio_endpoint="",
                ingest_image_enrichment=False,
                context_enrichment_enabled=False,
                langfuse_enabled=False,
                retrieval_min_quality=0,
            )
        )
        self.enterContext(patch("app.services.ingest.SessionLocal", self.sessions))
        headers = {"Authorization": "Bearer " + self.tokens["a"]}
        query = {"query": "甲市培训住宿上限", "knowledge_base_ids": ["kb"], "top_k": 5}

        def employee_results():
            result = self.call("POST", "/retrieval/search", query, who="b")
            return [(row["document_id"], row["content"]) for row in result["chunks"]]

        v1 = "甲市培训住宿上限为每晚450元。"
        v2 = "甲市培训住宿上限为每晚500元。"
        first = self.client.post(
            "/api/v1/knowledge-bases/kb/documents/upload",
            headers=headers,
            files={"files": ("travel.txt", v1.encode())},
        )
        self.assertEqual(first.status_code, 202, first.text)
        original = first.json()["items"][0]["document_id"]
        self.assertEqual(employee_results(), [(original, v1)])

        replacement = self.client.post(
            f"/api/v1/documents/{original}/versions",
            headers=headers,
            files={"file": ("travel.txt", v2.encode())},
            data={"version": "V2"},
        )
        self.assertEqual(replacement.status_code, 202, replacement.text)
        current = replacement.json()["document_id"]
        self.assertNotEqual(current, original)
        self.assertEqual(employee_results(), [(current, v2)])

        self.call("PATCH", f"/documents/{current}", {"status": "inactive"})
        self.assertEqual(employee_results(), [])

    def test_upload_to_private_kb_publishes_for_authorized_readers(self):
        self.grant("user:a", "owner")
        with (
            patch.multiple(
                settings,
                upload_dir=self.uploads,
                parser_backend="stub",
                allowed_upload_exts=".txt",
                minio_endpoint="",
                ingest_image_enrichment=False,
            ),
            patch("app.services.ingest.SessionLocal", self.sessions),
        ):
            result = self.client.post(
                "/api/v1/knowledge-bases/kb/documents/upload",
                headers={"Authorization": "Bearer " + self.tokens["a"]},
                files={"files": ("policy.txt", b"This is an internal procedure for manual review.")},
                data={"restricted_to": "user:a"},
            )
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.json()["created"], 1, result.text)
        item = result.json()["items"][0]
        doc = "/documents/" + item["document_id"]
        task = self.call("GET", "/jobs/" + item["job_id"])
        self.assertEqual(self.call("GET", doc)["status"], "ready", task)
        self.call("GET", doc, who="b", status=403)
        self.call("PUT", "/access" + doc, dict(principals=["user:a", "user:b"]))
        self.assertTrue(self.call("GET", doc + "/chunks", who="b"))
