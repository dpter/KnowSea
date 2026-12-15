"""评测队列、权限、指标和演示库升级的回归测试。"""

import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.api.deps import current_scope
from app.core.auth import AccessScope
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.ingest_schema import upgrade_ingest_schema
from app.db.models import Chunk, EvaluationCase, EvaluationRun, EvaluationSet, User
from app.main import app
from app.services import evaluation, evaluation_jobs as jobs
from app.services.chunk_quality import backfill_quality_scores

PREFIX = "/api/v1/evaluation-sets"


class EvaluationJobTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'evaluation.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        with self.sessions.begin() as db:
            db.add_all([
                User(id="admin-id", username="admin", password_hash="unused", role="admin", is_active=True),
                EvaluationSet(id="gold", name="黄金集", kb_ids=["kb-a"]),
                EvaluationSet(id="empty", name="空集"),
                EvaluationCase(id="c1", set_id="gold", question="时限是多少？", expected_docs=["doc-a"]),
                EvaluationCase(id="c2", set_id="gold", question="无依据问题", should_refuse=1),
            ])
        self.scope = AccessScope(user_id="admin-id", role="admin", is_admin=True)

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.object(jobs, "SessionLocal", self.sessions))
        self.enterContext(patch("app.services.query_understanding.llm_available", return_value=False))
        self.enterContext(patch.object(settings, "auth_enabled", True))
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_db: database, current_scope: lambda: self.scope,
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def submit(self):
        response = self.client.post(f"{PREFIX}/runs", json={
            "set_id": "gold", "config_snapshot": {"depth": "deep", "rerank_enabled": False},
        })
        self.assertEqual(response.status_code, 202, response.text)
        queued = response.json()
        self.assertEqual(response.headers["Location"], f"{PREFIX}/runs/{queued['id']}/status")
        return queued

    def status(self, run_id):
        response = self.client.get(f"{PREFIX}/runs/{run_id}/status")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_returns_202_and_runs_once_with_progress(self):
        with patch.object(jobs, "evaluate_cases") as evaluate:
            queued = self.submit()
            evaluate.assert_not_called()
        run_id = queued["id"]
        self.assertEqual((queued["status"], queued["case_count"], queued["completed_cases"]), ("queued", 2, 0))
        self.assertIsNone(queued["recall_at_5"])
        self.assertEqual(jobs._claim_next(), run_id)
        self.assertIsNone(jobs._claim_next())
        self.assertEqual(self.status(run_id)["status"], "running")

        def execute(cases, kb_ids, config, access, session_factory, progress):
            self.assertEqual([c.id for c in cases], ["c1", "c2"])
            self.assertEqual(kb_ids, ["kb-a"])
            self.assertEqual(config["depth"], "deep")
            self.assertEqual(access.user_id, "admin-id")
            self.assertEqual(self.engine.pool.checkedout(), 0)
            progress(1)
            self.assertEqual(self.status(run_id)["completed_cases"], 1)
            progress(2)
            return {"recall_at_5": 0.75, "details": [{"case_id": "c1"}]}

        with patch.object(jobs, "evaluate_cases", side_effect=execute):
            jobs._execute(run_id, Event())
        finished = self.status(run_id)
        self.assertEqual((finished["status"], finished["completed_cases"], finished["recall_at_5"]), ("completed", 2, 0.75))
        self.assertNotIn("details", finished)
        self.assertEqual(self.client.get(f"{PREFIX}/runs/{run_id}").json()["details"], [{"case_id": "c1"}])

    def test_worker_picks_up_a_task_already_in_db(self):
        run_id = self.submit()["id"]
        stop = Event()
        finished = Event()
        original_execute = jobs._execute

        def evaluate(cases, _kb_ids, _config, _access, _session_factory, progress):
            progress(len(cases))
            return {"recall_at_5": 1.0}

        def execute(run_id, stop):
            original_execute(run_id, stop)
            finished.set()

        with patch.object(jobs, "evaluate_cases", side_effect=evaluate), patch.object(jobs, "_execute", side_effect=execute):
            worker = Thread(target=jobs.run_worker, args=(stop,), daemon=True)
            worker.start()
            try:
                self.assertTrue(finished.wait(5), "队列任务没有被后台线程消费")
            finally:
                stop.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.status(run_id)["status"], "completed")

    def test_failure_does_not_leak_exception_or_publish_zero_metrics(self):
        run_id = self.submit()["id"]
        jobs._claim_next()

        def execute(_cases, _kb_ids, _config, _access, _session_factory, progress):
            progress(1)
            raise RuntimeError("private failure")

        with self.assertLogs(jobs.logger, level="ERROR"), patch.object(jobs, "evaluate_cases", side_effect=execute):
            jobs._execute(run_id, Event())
        failed = self.status(run_id)
        self.assertEqual((failed["status"], failed["completed_cases"]), ("failed", 1))
        self.assertIsNone(failed["recall_at_5"])
        self.assertIn("查看服务日志", failed["error_message"])
        self.assertNotIn("private failure", str(failed))

    def test_expired_lease_is_failed_without_touching_active_or_queued(self):
        interrupted = self.submit()["id"]
        active = self.submit()["id"]
        with self.sessions.begin() as db:
            for ident, deadline in [(interrupted, jobs._utc_now() - timedelta(minutes=1)),
                                     (active, jobs._utc_now() + timedelta(minutes=1))]:
                run = db.get(EvaluationRun, ident)
                run.status = "running"
                run.lease_expires_at = deadline
        pending = self.submit()["id"]
        jobs._expire_interrupted()
        self.assertEqual(self.status(interrupted)["status"], "failed")
        self.assertEqual(self.status(active)["status"], "running")
        self.assertEqual(jobs._claim_next(), pending)

    def test_requires_admin_and_rechecks_submitter_before_work(self):
        run_id = self.submit()["id"]
        self.scope = AccessScope(user_id="regular-user", kb_ids=["kb-a"])
        for suffix in ("", "/gold/cases", "/runs", f"/runs/{run_id}", f"/runs/{run_id}/status"):
            self.assertEqual(self.client.get(PREFIX + suffix).status_code, 403)
        self.assertEqual(self.client.post(f"{PREFIX}/runs", json={"set_id": "gold"}).status_code, 403)
        self.scope = AccessScope(user_id="admin-id", role="admin", is_admin=True)
        with self.sessions.begin() as db:
            db.get(User, "admin-id").is_active = False
        jobs._claim_next()
        with patch.object(jobs, "evaluate_cases") as evaluate:
            jobs._execute(run_id, Event())
            evaluate.assert_not_called()
        self.assertEqual(self.status(run_id)["status"], "failed")

    def test_rejects_empty_sets_and_invalid_config_before_queuing(self):
        self.assertEqual(self.client.post(f"{PREFIX}/runs", json={"set_id": "empty"}).status_code, 400)
        self.assertEqual(self.client.post(f"{PREFIX}/runs", json={
            "set_id": "gold", "config_snapshot": {"top_k": 500},
        }).status_code, 422)
        self.assertIsNone(jobs._claim_next())
        sets = {item["id"]: item for item in self.client.get(PREFIX).json()}
        self.assertEqual((sets["gold"]["case_count"], sets["gold"]["refuse_count"]), (2, 1))
        self.assertEqual(sets["empty"]["case_count"], 0)

    def test_real_evaluation_uses_depth_and_releases_db_before_model_call(self):
        run_id = self.submit()["id"]
        jobs._claim_next()
        hits = [SimpleNamespace(chunk_id=f"hit-{i}", document_id=f"other-{i}", document_title="资料", score=0.8)
                for i in range(5)]
        hits.append(SimpleNamespace(chunk_id="hit-5", document_id="doc-a", document_title="期望资料", score=0.7))

        def search(db, request, access):
            db.connection()  # 即使检索已借出连接，进入生成前也必须归还。
            self.assertEqual((request.top_k, request.recall_depth, request.rerank_enabled), (12, 40, False))
            return SimpleNamespace(chunks=hits, routes=[], rerank_applied=False)

        def answer(question, chunks):
            self.assertEqual(self.engine.pool.checkedout(), 0)
            self.assertEqual(len(chunks), 6)
            return SimpleNamespace(answer="答案", used=[], model="test", notes=[], refused=question == "无依据问题")

        with patch.object(evaluation.retriever, "search", side_effect=search), \
                patch.object(evaluation, "answer_from_chunks", side_effect=answer), \
                patch.object(evaluation, "llm_available", return_value=False):
            jobs._execute(run_id, Event())
        run = self.status(run_id)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["recall_at_5"], 0.0)
        self.assertEqual(run["refusal_accuracy"], 1.0)
        self.assertIsNone(run["groundedness"])
        self.assertEqual(run["metric_stats"]["groundedness"]["missing"], 2)
        rows = self.client.get(f"{PREFIX}/runs/{run_id}").json()["details"]
        self.assertEqual([r["judge_status"] for r in rows], ["unavailable", "unavailable"])
        self.assertEqual([r["actual_action"] for r in rows], ["answer", "refuse"])

    def test_old_database_preserves_history_and_adds_missing_columns(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("INSERT INTO evaluation_runs (id, set_id, config_snapshot, recall_at_5, mrr, "
                               "groundedness, hit_rate, answer_relevancy, context_precision, context_recall, "
                               "refusal_accuracy, case_count, duration_ms, details, status) VALUES "
                               "('history', 'gold', '{}', 0.9, 0, 0, 0, 0, 0, 0, 0, 2, 0, '[]', 'completed')")
            for column in ("requested_by", "completed_cases", "error_message", "lease_expires_at"):
                db.exec_driver_sql(f"ALTER TABLE evaluation_runs DROP COLUMN {column}")
            db.exec_driver_sql("ALTER TABLE chunks DROP COLUMN quality_score")
        upgrade_ingest_schema(self.engine)
        upgrade_ingest_schema(self.engine)
        self.assertIn("quality_score", {c["name"] for c in inspect(self.engine).get_columns("chunks")})
        history = self.status("history")
        self.assertEqual((history["status"], history["completed_cases"], history["recall_at_5"]), ("completed", 2, 0.9))

    def test_quality_backfill_advances_past_whitespace_only_chunks(self):
        with self.sessions.begin() as db:
            db.add_all([Chunk(id="a", document_id="doc-a", kb_id="kb-a", content="  "),
                        Chunk(id="b", document_id="doc-a", kb_id="kb-a", content="工单应在三十分钟内升级。")])
        with self.sessions() as db:
            self.assertEqual(backfill_quality_scores(db, batch_size=1), 1)
            self.assertEqual(db.get(Chunk, "a").quality_score, 0)
            self.assertGreater(db.get(Chunk, "b").quality_score, 0)

    def test_report_tracks_partial_recall_missing_labels_and_inapplicable_cases(self):
        with self.sessions.begin() as db:
            db.get(EvaluationSet, "gold").version = "travel-v2"
            db.get(EvaluationCase, "c1").expected_docs = ["doc-a", "doc-b", "doc-a"]
            db.add(EvaluationCase(id="c3", set_id="gold", question="未标注来源的普通题"))
        run_id = self.client.post(f"{PREFIX}/runs", json={
            "set_id": "gold", "config_snapshot": {"evaluation_mode": "retrieval"},
        }).json()["id"]
        hits = [SimpleNamespace(chunk_id=f"p{i}", document_id="doc-a" if i < 5 else "doc-b",
                                document_title="办法", score=1) for i in range(6)]
        with patch.object(evaluation.retriever, "search", return_value=SimpleNamespace(
                chunks=hits, routes=[], rerank_applied=False)):
            jobs._execute(jobs._claim_next(), Event())
        # 历史报告不能读取此刻的评测集版本。
        with self.sessions.begin() as db:
            db.get(EvaluationSet, "gold").version = "travel-v3"
        report = self.client.get(f"{PREFIX}/runs/{run_id}").json()
        self.assertEqual(report["id"], run_id)
        self.assertEqual(report["config_snapshot"]["set_version"], "travel-v2")
        self.assertEqual(report["case_count"], 3)
        self.assertEqual(report["metrics"]["recall_at_5"], 0.5)
        self.assertEqual(report["metric_stats"]["recall_at_5"],
                         {"count": 1, "coverage": 0.3333, "eligible": 2, "missing": 1})
        cases = {row["case_id"]: row for row in report["details"]}
        self.assertEqual(cases["c1"]["missed_docs"], ["doc-b"])
        self.assertIsNone(cases["c2"]["missed_docs"])
        self.assertIsNone(cases["c3"]["missed_docs"])
        self.assertIsNone(cases["c1"]["judge_status"])
        self.assertIsNone(cases["c1"]["actual_action"])
        self.assertIsNone(report["metrics"]["faithfulness"])
        self.assertEqual(report["metric_stats"]["groundedness"]["eligible"], 0)
        self.assertEqual(report["metric_stats"]["groundedness"]["missing"], 0)

    def test_end_to_end_separates_clarification_and_no_evidence_with_complete_scores(self):
        from app.services.query_understanding import QueryPlan

        run_id = self.submit()["id"]
        plans = [QueryPlan("缺少城市", "缺少城市", clarify="哪座城市？"), QueryPlan("无依据", "无依据")]
        scores = {"faithfulness": 0, "answer_relevancy": 1, "context_precision": 0, "context_recall": 0}
        with (
            patch.object(evaluation, "understand", side_effect=plans),
            patch.object(evaluation.retriever, "search", return_value=SimpleNamespace(
                chunks=[], routes=[], rerank_applied=False)) as search,
            patch.object(evaluation, "llm_available", return_value=True),
            patch.object(evaluation, "_judge", return_value=scores),
        ):
            jobs._execute(jobs._claim_next(), Event())
        search.assert_called_once()
        report = self.client.get(f"{PREFIX}/runs/{run_id}").json()
        self.assertEqual([r["actual_action"] for r in report["details"]], ["clarify", "refuse"])
        self.assertEqual([r["judge_status"] for r in report["details"]], ["complete", "complete"])
        self.assertEqual(report["metrics"]["faithfulness"], 0)
        self.assertEqual(report["metric_stats"]["groundedness"]["missing"], 0)
        self.assertEqual(report["metrics"]["refusal_accuracy"], 0.5)

    def test_retrieval_only_has_no_generation_and_distinguishes_missing_from_zero(self):
        run = self.client.post(f"{PREFIX}/runs", json={
            "set_id": "gold", "config_snapshot": {"evaluation_mode": "retrieval"},
        }).json()
        with patch.object(evaluation, "understand") as plan, patch.object(evaluation, "llm_available") as available, \
                patch.object(evaluation, "answer_from_chunks") as answer, patch.object(evaluation, "_judge") as judge, \
                patch.object(evaluation.retriever, "search", return_value=SimpleNamespace(
                    chunks=[], routes=[], rerank_applied=False)):
            jobs._execute(jobs._claim_next(), Event())
            for mock in (plan, available, answer, judge):
                mock.assert_not_called()
        status = self.status(run["id"])
        self.assertEqual(status["status"], "completed")
        self.assertEqual(status["recall_at_5"], 0.0)
        self.assertEqual(status["metric_stats"]["recall_at_5"],
                         {"count": 1, "coverage": 0.5, "eligible": 1, "missing": 0})
        self.assertIsNone(status["groundedness"])
        self.assertIsNone(status["refusal_accuracy"])
        self.assertEqual(status["metric_stats"]["groundedness"]["count"], 0)

    def test_end_to_end_reuses_query_and_context_with_partial_scoring(self):
        from app.schemas.retrieval import RetrievedChunk
        from app.services.query_understanding import QueryPlan
        chunk = RetrievedChunk(chunk_id="c", document_id="doc-a", document_title="制度", kb_id="kb-a",
                               content="请参阅下文。", score=1, section_context="最长三天。")
        run_id = self.submit()["id"]
        with patch.object(evaluation, "understand", return_value=QueryPlan("原文", "改写", filters={"version": "2"})), \
                patch.object(evaluation.retriever, "search", return_value=SimpleNamespace(
                    chunks=[chunk], routes=[], rerank_applied=False)) as search, \
                patch.object(evaluation, "llm_available", return_value=True), \
                patch("app.services.chat.llm_available", return_value=False), \
                patch.object(evaluation, "_judge", side_effect=[{"faithfulness": 0}, None]) as judge:
            jobs._execute(jobs._claim_next(), Event())
        self.assertEqual(search.call_args.args[1].query, "改写")
        self.assertEqual(search.call_args.args[1].filters, {"version": "2"})
        self.assertIn("最长三天", judge.call_args.args[2])
        status = self.status(run_id)
        self.assertEqual(status["groundedness"], 0)
        self.assertEqual(status["metric_stats"]["groundedness"],
                         {"count": 1, "coverage": 0.5, "eligible": 2, "missing": 1})
        self.assertEqual(status["metric_stats"]["answer_relevancy"]["missing"], 2)
        rows = self.client.get(f"{PREFIX}/runs/{run_id}").json()["details"]
        self.assertEqual([r["judge_status"] for r in rows], ["partial", "failed"])
        self.assertEqual(rows[0]["missed_docs"], [])
        self.assertEqual(rows[0]["actual_action"], "excerpt")
        self.assertIsNone(status["answer_relevancy"])
