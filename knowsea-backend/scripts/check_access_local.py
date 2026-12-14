"""本地权限联调：在后端目录执行 python -m scripts.check_access_local。

仅显式运行；真实 MySQL、Milvus、BGE-M3 和 FastAPI，不调用外部生成服务。
"""

import os
import secrets
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from app.core.config import settings

QUERY = "海星工单超时处理规则"
LOCAL = {"127.0.0.1", "localhost"}


class LocalAccessCheck(unittest.TestCase):
    def setUp(self):
        # 在导入 app.db.base（创建全局引擎）和 app.main 之前隔离全部写入目标。
        url = make_url(settings.database_url)
        self.assertEqual(url.drivername, "mysql+pymysql")
        self.assertIn(url.host, LOCAL)
        self.assertIn(settings.milvus_host, LOCAL)
        self.assertFalse(set(url.query) - {"charset"}, "联调只接受 charset 连接参数")
        self.assertEqual(settings.vector_store, "milvus")
        self.assertTrue(settings.milvus_hybrid)
        name = "knowsea_acl_it_" + secrets.token_hex(10)
        self.assertNotIn(name, (url.database, settings.milvus_collection))
        self.enterContext(patch.dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1"))
        self.enterContext(
            patch.multiple(
                settings,
                database_url=url.set(database=name).render_as_string(hide_password=False),
                milvus_collection=name,
                upload_dir=self.enterContext(TemporaryDirectory()),
                app_env="test",
                auth_enabled=True,
                auth_token_secret=secrets.token_hex(32),
                log_file_enable=False,
                log_console_level="WARNING",
                minio_endpoint="",
                context_enrichment_enabled=False,
                ingest_image_enrichment=False,
                embedding_sidecar_python="",
                embedding_sidecar_root="",
                allowed_upload_exts=".txt",
                retrieval_min_quality=0.0,
                openai_api_key="",
                openai_base_url="",
            )
        )
        server = create_engine(url.set(database="information_schema"), isolation_level="AUTOCOMMIT")
        self.addCleanup(server.dispose)
        with server.connect() as conn:
            version = conn.scalar(text("SELECT VERSION()"))
            # 不使用 IF NOT EXISTS：重名即失败，绝不接管已有库。
            conn.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci")
        self.addCleanup(self.drop_database, server, name)
        print(f"MySQL {version} | 临时库和集合：{name}", flush=True)

        from app.db.base import SessionLocal, engine
        from app.integrations.vectorstores import MilvusVectorStore, get_vector_store

        self.addCleanup(engine.dispose)
        self.assertEqual(engine.url.database, name)
        with engine.connect() as conn:
            self.assertEqual(conn.scalar(text("SELECT DATABASE()")), name)
        self.sessions = SessionLocal
        self.store = get_vector_store()
        self.assertIsInstance(self.store, MilvusVectorStore)
        self.assertEqual(self.store.collection, name)
        self.milvus = self.store._connect()
        self.addCleanup(self.milvus.close)
        self.assertFalse(self.milvus.has_collection(name))
        print(f"Milvus {self.milvus.get_server_version()} | 创建双路向量索引", flush=True)
        self.assertTrue(self.store._ensure_collection(settings.embedding_dim, need_sparse=True))
        self.addCleanup(self.drop_collection, name)
        self.assertTrue({"dense_vector", "sparse_vector"} <= self.store._field_names())

    def drop_database(self, server, name):
        with server.connect() as conn:
            conn.exec_driver_sql(f"DROP DATABASE `{name}`")
            self.assertIsNone(
                conn.scalar(text("SELECT schema_name FROM schemata WHERE schema_name=:n"), {"n": name})
            )
        print("已清理临时 MySQL 库", flush=True)

    def drop_collection(self, name):
        self.milvus.drop_collection(name)
        self.assertFalse(self.milvus.has_collection(name))
        print("已清理临时 Milvus 集合", flush=True)

    def api(self, method, path, body=None, who="admin", status=200, **kwargs):
        headers = {"Authorization": "Bearer " + self.tokens[who]} if who else {}
        response = self.client.request(
            method, settings.api_prefix + path, headers=headers, json=body, **kwargs
        )
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text[:300]}")
        return response.json()

    def grant(self, principal, tier, kb="ops"):
        return self.api("PUT", "/access/grants/" + kb, dict(principal=principal, tier=tier))["id"]

    def migrate(self):
        from app.core.auth import hash_password
        from app.db.base import Base, engine, init_db
        from app.db.models import KnowledgeBase, User
        from app.main import app, initialize_directory

        Base.metadata.create_all(engine, tables=[User.__table__, KnowledgeBase.__table__])
        password = secrets.token_urlsafe(18)
        encoded = hash_password(password)
        with self.sessions.begin() as db:
            db.add_all(
                [
                    KnowledgeBase(id="ops", name="运营"),
                    KnowledgeBase(id="hr", name="人事"),
                    User(
                        id="admin",
                        username="admin",
                        role="admin",
                        password_hash=encoded,
                        security_levels=["公开", "内部", "机密"],
                    ),
                    User(
                        id="reader",
                        username="reader",
                        department="客服",
                        password_hash=encoded,
                        kb_ids=["ops"],
                        security_levels=["公开", "内部"],
                    ),
                ]
            )
        for _ in range(2):
            init_db()
            with self.sessions() as db:
                initialize_directory(db)
        # 不进入 lifespan：避免恢复任务、运行后台评测和预热。
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.tokens = {}
        for username in ("admin", "reader"):
            result = self.api("POST", "/auth/login", dict(username=username, password=password), who=None)
            self.tokens[username] = result["token"]
        self.assertEqual(self.api("GET", "/auth/me")["kb_ids"], [])
        self.assertEqual(self.api("GET", "/auth/me", who="reader")["kb_ids"], ["ops"])
        self.assertEqual(self.api("GET", "/access/events?action=migration")["total"], 2)
        (migrated,) = self.api("GET", "/access/grants/ops")
        self.assertEqual(migrated["principal"], "user:reader")
        self.api("DELETE", "/access/grants/" + migrated["id"])
        with self.sessions() as db:
            initialize_directory(db)
        self.assertEqual(self.api("GET", "/access/grants/ops"), [])
        print("旧账号迁移、重复初始化、撤权后重启：通过", flush=True)

    def upload(self, label, kb="ops", **fields):
        from app.db.models import Chunk, Document, IngestJob, TaskAuthority

        content = f"{QUERY}：请在时限内联系主管。联调标识 {label}。"
        result = self.api(
            "POST",
            f"/knowledge-bases/{kb}/documents/upload",
            status=202,
            files={"files": (label + ".txt", content.encode())},
            data=fields,
        )
        self.assertEqual(result["created"], 1, result)
        item = result["items"][0]
        with self.sessions() as db:
            doc = db.get(Document, item["document_id"])
            job = db.get(IngestJob, item["job_id"])
            self.assertEqual(doc.status, "ready", f"{label}: {job.error_code} / {job.error_message}")
            self.assertEqual(db.get(TaskAuthority, job.id).user_id, "admin")
            chunk = db.scalars(select(Chunk).filter_by(document_id=doc.id)).one()
            self.assertEqual(chunk.ingest_revision, doc.active_revision)
            self.assertEqual(chunk.vector_id, chunk.id)
            self.assertIn(content, chunk.content)
            self.docs[label], self.chunks[label] = doc.id, chunk.id

    def search(self, mode="hybrid", *, rerank=False):
        return self.api(
            "POST", "/retrieval/search", dict(query=QUERY, mode=mode, rerank_enabled=rerank), "reader"
        )

    def filtered_search(self):
        from app.integrations.vectorstores.milvus import MilvusVectorStore

        # 透传真实检索，记录 SQL 回填之前的候选，防止关键词降级或事后裁剪掩盖问题。
        observed = {}
        original = MilvusVectorStore._search_field

        def record(store, *args, **kwargs):
            hits = original(store, *args, **kwargs)
            observed.setdefault(kwargs["anns_field"], set()).update(hit.chunk_id for hit in hits)
            return hits

        with patch.object(MilvusVectorStore, "_search_field", record):
            hybrid = self.search()
        return hybrid, observed

    def check_routes(self):
        from app.lm.embedding import get_bge_m3_ef

        self.milvus.flush(self.store.collection)
        self.milvus.load_collection(self.store.collection)
        with self.sessions() as db:
            raw = self.store.search_routes(db, QUERY)
        self.assertEqual(set(raw), {"dense", "sparse"})
        for hits in raw.values():
            self.assertSetEqual({hit.chunk_id for hit in hits}, set(self.chunks.values()))
        print(
            f"{type(get_bge_m3_ef()).__name__} {settings.embedding_dim} 维 | "
            f"未过滤 dense={len(raw['dense'])}, sparse={len(raw['sparse'])}",
            flush=True,
        )

        hybrid, observed = self.filtered_search()
        expected = {self.chunks["normal"]}
        self.assertEqual(observed, {"dense_vector": expected, "sparse_vector": expected})
        for result, names in (
            (hybrid, {"dense", "sparse"}),
            (self.search("vector"), {"dense"}),
            (self.search("bm25"), {"sparse"}),
        ):
            self.assertEqual({r["name"]: r["hit_count"] for r in result["routes"]}, {n: 1 for n in names})
            (row,) = result["chunks"]
            self.assertEqual(row["document_id"], self.docs["normal"])
            self.assertEqual(set(row["routes"]), names)
            self.assertGreater(row["rrf_score"], 0)
        print(
            f"过滤后 dense=1, sparse=1 | RRF={hybrid['chunks'][0]['rrf_score']} | MySQL 回填：通过",
            flush=True,
        )

    def check_versions(self):
        from app.db.models import Chunk
        from app.lm.embedding import generate_embeddings

        # 同文档的旧版、升级前无版本号的切片、未发布批次，以及只剩向量的孤立记录。
        with self.sessions.begin() as db:
            for key, revision in (("old", "v0"), ("legacy", None), ("pending", "v2")):
                db.add(
                    Chunk(
                        id=key,
                        kb_id="ops",
                        document_id=self.docs["normal"],
                        content=QUERY,
                        ingest_revision=revision,
                        vector_status="pending" if key == "pending" else "ready",
                    )
                )
        vector = generate_embeddings([QUERY])
        items = [
            dict(
                chunk_id=key, kb_id="ops", dense_vector=vector["dense"][0], sparse_vector=vector["sparse"][0]
            )
            for key in ("old", "legacy", "pending", "orphan")
        ]
        self.assertEqual(self.store.upsert(items), len(items))
        result, raw = self.filtered_search()
        current = self.chunks["normal"]
        self.assertEqual([c["chunk_id"] for c in result["chunks"]], [current])
        expected = {current, "orphan"}
        self.assertEqual(raw, {"dense_vector": expected, "sparse_vector": expected})
        print("旧版和未发布切片预过滤、孤立向量回填复核：通过", flush=True)

    def check_limit(self):
        from sqlalchemy import insert

        from app.db.models import Chunk

        # 之前有 3 条受限内容和 3 条非当前版本；补到边界再多加一条。
        secret = self.docs["secret"]
        with self.sessions.begin() as db:
            db.execute(
                insert(Chunk),
                [
                    dict(id=f"blocked-{i:032}", kb_id="ops", document_id=secret, content=QUERY)
                    for i in range(4096 - 6)
                ],
            )
        result, raw = self.filtered_search()
        self.assertEqual(set(raw), {"dense_vector", "sparse_vector"})
        self.assertEqual([c["document_id"] for c in result["chunks"]], [self.docs["normal"]])
        with self.sessions.begin() as db:
            db.add(Chunk(id="overflow", kb_id="ops", document_id=secret, content=QUERY))
        result, raw = self.filtered_search()
        self.assertEqual(raw, {})
        self.assertEqual([r["name"] for r in result["routes"]], ["keyword"])
        self.assertEqual([c["document_id"] for c in result["chunks"]], [self.docs["normal"]])
        print("4096 条排除项走双路、4097 条走权限过滤后的关键词检索：通过", flush=True)

    def check_account(self, group):
        role = self.api("POST", "/access/roles", dict(name="联调角色", permissions=["ask"]))["id"]
        profile = dict(
            id="reader", username="reader", display_name="联调员", main="root", groups=[group], roles=[role]
        )
        self.api("POST", "/access/users", profile)
        self.assertEqual(self.search()["total"], 0)
        self.api("POST", "/access/roles", dict(id=role, name="联调角色", permissions=["read", "ask"]))
        self.assertEqual(self.search()["total"], 1)
        self.api("POST", "/access/users", dict(**profile, active=False))
        self.api("GET", "/auth/me", who="reader", status=401)
        self.api("POST", "/access/users", profile)
        self.api("GET", "/auth/me", who="reader", status=401)
        print("自定义角色变更、停用后重新启用不恢复旧令牌：通过", flush=True)

    def check_chat(self, principal):
        from app.db.models import MessageOrigin
        from app.services import chat
        from app.services.query_understanding import QueryPlan

        reply = "请及时上报[1]"
        with (
            patch.object(chat, "understand", return_value=QueryPlan(QUERY, QUERY)) as understand,
            patch.object(chat, "llm_available", return_value=True) as available,
            patch.object(
                chat, "complete_with_info", return_value=(reply, SimpleNamespace(model="local"), 5)
            ) as llm,
        ):
            readable = self.api("POST", "/chat/completions", {"question": QUERY}, "reader")
            self.assertEqual([c["document_id"] for c in readable["citations"]], [self.docs["normal"]])
            self.assertIn("联调标识 normal", readable["citations"][0]["content"])
            llm.reset_mock()
            grant_id = self.grant(principal, "ask")
            self.api("GET", "/documents/" + self.docs["normal"], who="reader", status=403)
            self.assertEqual(self.search()["total"], 0)
            previous = self.api("GET", f"/chat/sessions/{readable['session_id']}/messages", who="reader")[-1]
            self.assertEqual(previous["content"], reply)
            self.assertEqual(previous["citations"], [])
            self.assertEqual(previous["trace"], [])
            answer = self.api("POST", "/chat/completions", {"question": QUERY}, "reader")
            self.assertEqual(answer["answer"], reply)
            for key in ("citations", "retrieved", "trace"):
                self.assertEqual(answer[key], [])
            prompt = llm.call_args.args[0][-1]["content"]
            self.assertIn("联调标识 normal", prompt)
            for label in self.docs.keys() - {"normal"}:
                self.assertNotIn("联调标识 " + label, prompt)
            with self.sessions() as db:
                origin = db.get(MessageOrigin, answer["assistant_message_id"])
                self.assertEqual(origin.document_ids, [self.docs["normal"]])
            history = f"/chat/sessions/{answer['session_id']}/messages"
            self.assertEqual(self.api("GET", history, who="reader")[-1]["content"], reply)
            available.return_value = False
            offline = self.api("POST", "/chat/completions", {"question": QUERY}, "reader")
            self.assertTrue(offline["refused"])
            self.assertNotIn("联调标识", str(offline))
            self.api("DELETE", "/access/grants/" + grant_id)
            self.assertNotIn(reply, str(self.api("GET", history, who="reader")))
            self.assertEqual(self.search()["total"], 0)
            available.return_value = True
            follow = self.api(
                "POST", "/chat/completions", dict(question=QUERY, session_id=answer["session_id"]), "reader"
            )
            self.assertTrue(follow["refused"])
            self.assertEqual(understand.call_args.args[1], [])
            llm.assert_called_once()
        print("仅问答、模型不可用、撤权后的历史与续问：通过", flush=True)

    def test_local_access(self):
        self.migrate()
        for kb in ("ops", "hr"):
            self.grant("user:admin", "owner", kb)
        self.docs, self.chunks = {}, {}
        self.upload("normal")
        self.upload("secret", security_level="机密")
        self.upload("restricted", restricted_to="user:admin")
        self.upload("expired", valid_to="2000-01-01")
        self.upload("other", kb="hr")
        print("两个知识库、五份 TXT 上传、解析、向量写入和发布：通过", flush=True)
        group = self.api(
            "POST", "/access/nodes", dict(kind="group", name="协作组", code="G", members=["reader"])
        )
        self.grant("tree:root", "read", "hr")
        self.assertEqual(self.search()["chunks"][0]["document_id"], self.docs["other"])
        self.grant("user:reader", "deny", "hr")
        self.assertEqual(self.search()["total"], 0)
        principal = "group:" + group["id"]
        self.grant(principal, "read")
        for label, doc_id in self.docs.items():
            self.api("GET", "/documents/" + doc_id, who="reader", status=200 if label == "normal" else 403)
        self.check_routes()
        self.check_versions()
        path = "/access/documents/" + self.docs["restricted"]
        self.api("PUT", path, {"principals": ["user:admin", principal]})
        self.assertEqual(
            {r["document_id"] for r in self.search()["chunks"]},
            {self.docs["normal"], self.docs["restricted"]},
        )
        if settings.rerank_enabled:
            ranked = self.search(rerank=True)
            self.assertTrue(ranked["rerank_applied"])
            self.assertEqual(ranked["total"], 2)
            self.assertTrue(all(row["rerank_score"] is not None for row in ranked["chunks"]))
            print("本地 BGE 重排：通过", flush=True)
        self.api("PUT", path, {"principals": ["user:admin"]})
        self.check_chat(principal)
        self.grant(principal, "read")
        self.check_limit()
        self.check_account(group["id"])
        self.assertEqual(self.api("GET", "/access/events?action=grant.revoke")["total"], 2)


if __name__ == "__main__":
    unittest.main()
