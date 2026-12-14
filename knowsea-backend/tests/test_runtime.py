from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Chunk, Document, IngestJob, KnowledgeBase, ChatSession, SyncRun
from app.schemas.chat import ChatRequest
from app.schemas.retrieval import RetrievedChunk, SearchResponse
from app.services import chat, ingest, connectors
from app.services.job_resume import collect_resumable_jobs
from app.services.query_understanding import QueryPlan


class RuntimeTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(directory, 'test.db').as_posix()}", connect_args={'timeout': 0.2})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id='kb', name='测试库'))
            db.add(Document(id='doc', kb_id='kb', title='手册', status='ready', active_revision='live'))
            db.add(Chunk(id='c', document_id='doc', kb_id='kb', content='点检', ingest_revision='live'))
            db.add(ChatSession(id='s', title='记录', user='u'))

    def test_chat_releases_connections_and_counts_once_on_refusal(self):
        chunk = RetrievedChunk(chunk_id='c', document_id='doc', document_title='手册', kb_id='kb', content='点检', score=1)
        result = SearchResponse(query='点检', mode='hybrid', total=2, chunks=[chunk, chunk], took_ms=0)

        def plan(q, history):
            self.assertEqual(self.engine.pool.checkedout(), 0)
            return QueryPlan(q, q)

        def generate(q, chunks):
            self.assertEqual(self.engine.pool.checkedout(), 0)
            with self.sessions.begin() as other:
                other.execute(update(Chunk).values(hit_count=Chunk.hit_count + 1))
            return chat.Generation('拒答', True, '低接地分', [], 'none')

        with self.sessions() as db, patch.object(chat, 'understand', plan), \
                patch.object(chat.retriever, 'search', return_value=result), patch.object(chat, 'answer_from_chunks', generate):
            chat.chat(db, ChatRequest(question='点检', session_id='s', knowledge_base_ids=['kb']))
            self.assertEqual(db.get(Chunk, 'c').hit_count, 2)

    def test_expired_worker_cannot_publish_or_mark_new_owner_failed(self):
        with self.sessions.begin() as db:
            ident = ingest.enqueue(db, db.get(Document, 'doc'), 'test').id
        runs = []

        def stalled(run):
            runs.append(run)
            run.log('first')
            with self.sessions.begin() as other:
                other.add_all([Chunk(id=key, document_id='doc', kb_id='kb', content='暂存',
                                     ingest_revision=rev, vector_status='pending')
                               for key, rev in [('pending', run.revision), ('other', 'unrelated')]])
            with self.sessions() as other:
                self.assertEqual(collect_resumable_jobs(other), [])
                other.execute(update(IngestJob).values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
                other.commit()
                self.assertEqual(collect_resumable_jobs(other), [(ident, 'doc', ['pending'])])
                other.execute(update(IngestJob).values(status='running', execution_id='new',
                              lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=1)))
                other.commit()
            run.publish({'indexed': 1, 'chunk_count': 1})

        with patch.object(ingest, 'SessionLocal', self.sessions), patch.object(ingest, 'build_import_graph', stalled):
            ingest.process_document(ident, 'doc')
        self.assertEqual(len(runs), 1)
        with self.sessions() as db:
            self.assertEqual(db.get(IngestJob, ident).status, 'running')
            self.assertEqual(db.get(Document, 'doc').active_job_id, ident)
            self.assertEqual(set(db.scalars(select(Chunk.id))), {'c', 'other'})

    def test_active_sync_survives_startup(self):
        with self.sessions() as db:
            db.add(SyncRun(id='r', connector_id='x', status='running',
                           lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=1)))
            db.commit()
            self.assertEqual(connectors.close_stale_runs(db), 0)

    def test_keyword_filters_before_cutoff_for_all_modes_and_archived_libraries(self):
        from app.core.config import settings
        from app.schemas.retrieval import SearchRequest
        from app.services.retrieval import retriever
        with self.sessions.begin() as db:
            db.add(Document(id='old', kb_id='kb', title='历史', valid_to='2000-01-01', status='ready'))
            for i in range(24):
                db.add(Chunk(id=f'a{i}', kb_id='kb', document_id='old', content='设备点检'))
        with self.sessions() as db, patch.object(settings, 'vector_store', 'keyword'), \
                patch.object(settings, 'retrieve_valid_only', True):
            for mode in ('bm25', 'hybrid', 'vector'):
                request = SearchRequest(query='设备点检', mode=mode, recall_depth=12, rerank_enabled=False)
                result = retriever.search(db, request)
                self.assertEqual([c.chunk_id for c in result.chunks], ['c'])
                self.assertEqual(result.routes[0].name, 'keyword')
            db.execute(update(KnowledgeBase).values(status='archived'))
            db.commit()
            self.assertEqual(retriever.search(db, request).chunks, [])

    def test_hybrid_refills_filtered_vectors_and_removes_subthreshold_dense_vote(self):
        from unittest.mock import Mock
        from app.integrations.vectorstores.base import ScoredChunk
        from app.schemas.retrieval import SearchRequest
        from app.services.retrieval import retriever
        store = Mock()
        store.search_routes.side_effect = [
            {'dense': [ScoredChunk('missing', 1)]},
            {'dense': [ScoredChunk('missing', 1), ScoredChunk('c', 0.1)], 'sparse': [ScoredChunk('c', 0.9)]},
        ]
        request = SearchRequest(query='设备点检', threshold=0.5, recall_depth=1, rerank_enabled=False)
        with self.sessions() as db, patch('app.services.retrieval.get_vector_store', return_value=store):
            result = retriever.search(db, request)
        self.assertEqual(result.chunks[0].routes, ['sparse'])
        self.assertEqual([c.kwargs['top_k'] for c in store.search_routes.call_args_list], [1, 2])

    def test_bad_rerank_response_keeps_fused_order(self):
        from app.services.rerank import rerank_docs
        docs = [{'chunk_id': 'a'}, {'chunk_id': 'b'}]
        with patch('app.services.rerank.get_reranker_model') as model:
            for scores in ([1], [1, float('nan')]):
                model.return_value.compute_score.return_value = scores
                self.assertEqual(rerank_docs('问题', docs), (docs, False))

    def test_summary_queries_are_bounded_to_page_and_owner(self):
        from sqlalchemy import event
        from app.api.chat import session_page
        from app.core.auth import AccessScope
        from app.db.models import ChatMessage
        with self.sessions.begin() as db:
            db.add(ChatSession(id='private', title='其他人的会话', user='other'))
            for i in range(101):
                ident = f's{i:03}'
                db.add(ChatSession(id=ident, title='会话', user='u', kb_id='kb'))
                for turn in [2, 1]:
                    db.add(ChatMessage(id=f'{ident}-{turn}', session_id=ident, role='user',
                                       content=f'问题{turn}', turn_no=turn))
                    db.add(ChatMessage(id=f'{ident}-a{turn}', session_id=ident, role='assistant',
                                       content='正文不应返回', turn_no=turn, token=turn))
        queries = []
        event.listen(self.engine, 'before_cursor_execute', lambda *args: queries.append(args[2]))
        with self.sessions() as db:
            for size in (10, 100):
                queries.clear()
                page = session_page(1, size, True, db, AccessScope(username='u'))
                self.assertEqual(len(queries), 3)
                self.assertEqual((page['total'], len(page['items'])), (102, size))
                for item in page['items']:
                    self.assertNotEqual(item['id'], 'private')
                    if item['id'] != 's':
                        self.assertEqual((item['question'], item['token'], item['kb_name']), ('问题1', 1, '测试库'))

    def test_long_call_heartbeat_uses_own_session_and_expiry_cannot_be_revived(self):
        from threading import Event
        from app.db import leases
        renewed = Event()
        original = leases.renew
        initial = leases.now() + timedelta(seconds=2)
        with self.sessions.begin() as db:
            db.add(IngestJob(id='long', execution_id='owner', status='running', lease_expires_at=initial))

        def observe(db, *args):
            original(db, *args)
            renewed.set()

        with patch.object(leases, 'LEASE_SECONDS', 0.15), patch.object(leases, 'renew', observe), \
                patch.object(leases, 'deadline', return_value=initial + timedelta(minutes=1)), \
                leases.heartbeat(self.sessions, IngestJob, 'long', 'owner'):
            self.assertTrue(renewed.wait(2))
        with self.sessions.begin() as db:
            self.assertGreater(db.get(IngestJob, 'long').lease_expires_at, initial)
            db.execute(update(IngestJob).values(lease_expires_at=leases.now() - timedelta(seconds=1)))
            with self.assertRaises(leases.LeaseLost):
                leases.renew(db, IngestJob, 'long', 'owner')

    def test_lease_upgrade_idempotent(self):
        from sqlalchemy import inspect
        from app.db.ingest_schema import upgrade_ingest_schema
        with self.engine.begin() as db:
            for table in ('ingest_jobs', 'sync_runs'):
                for column in ('lease_expires_at', 'execution_id'):
                    db.exec_driver_sql(f'ALTER TABLE {table} DROP COLUMN {column}')
        upgrade_ingest_schema(self.engine)
        upgrade_ingest_schema(self.engine)
        for table in ('ingest_jobs', 'sync_runs'):
            columns = {column['name'] for column in inspect(self.engine).get_columns(table)}
            self.assertTrue({'lease_expires_at', 'execution_id'} <= columns)
