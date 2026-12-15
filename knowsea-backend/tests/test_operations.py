"""质量、定时同步、检索模型策略与告警；全部使用临时库和隔离目录。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api.deps import current_scope
from app.core.auth import AccessScope
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.ingest_schema import upgrade_ingest_schema
from app.db.leases import now
from app.db.models import (ChatMessage, ChatSession, Chunk, Connector, Document, IngestJob, KnowledgeBase,
                           ModelChangeLog, ResourceGrant, SyncRun, TaskAuthority, User)
from app.main import app
from app.schemas.retrieval import SearchRequest
from app.services import billing, connectors, monitoring, profiles, sync_scheduler, vector_admin
from app.db.models import AlertDelivery, IndexRun, Membership, DirectoryNode
from app.services.access import bootstrap, resolve
from app.services.model_tuning import embedding_batch
from app.services.retrieval import retriever


class OperationsTests(TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.root = tmp / 'source'
        self.root.mkdir()
        self.engine = create_engine(f"sqlite:///{(tmp / 'ops.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([User(id='u', username='operator', password_hash='unused', role='admin'),
                        KnowledgeBase(id='k', name='测试'), KnowledgeBase(id='other', name='另一个库'),
                        ResourceGrant(id='grant', principal='user:u', kb_id='k', tier='manage')])
        with self.sessions() as db:
            bootstrap(db)
            monitoring.ensure_rules(db)
            from app.services.profiles import ensure_bindings
            ensure_bindings(db)
            db.commit()
            self.scope = resolve(db, db.get(User, 'u'))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {current_scope: lambda: self.scope, get_db: database}))
        self.enterContext(patch.object(monitoring, 'probes', return_value={}))
        # 规则更新路由单独导入了 probes，不能让开发机负载产生额外告警。
        self.enterContext(patch('app.api.monitoring.probes', return_value={}))
        self.enterContext(patch.multiple(settings, alert_webhook_url='', retrieval_models_root='', milvus_metric_type='COSINE', monitor_model_url='', auth_enabled=True, vector_store='keyword', rerank_enabled=True,
                                         connector_allowed_roots=str(self.root), embedding_dim=2, milvus_hybrid=True))
        self.enterContext(patch.object(sync_scheduler, 'SessionLocal', self.sessions))
        self.enterContext(patch.object(connectors, 'SessionLocal', self.sessions))
        self.client = TestClient(app, base_url='http://testserver/api/v1/')
        self.addCleanup(self.client.close)

    def seed_chunks(self):
        with self.sessions.begin() as db:
            for name, kb, level in [('doc', 'k', '内部'), ('hidden', 'k', '机密'), ('other', 'other', '内部'),
                                    ('expired', 'k', '内部'), ('blocked', 'k', '内部')]:
                db.add(Document(id=name, title=name, kb_id=kb, security_level=level, active_revision='live',
                                status='ready', valid_to='2010-01-01' if name == 'expired' else None))
                db.add(Chunk(id=name, kb_id=kb, document_id=name, content='申请年假', quality_score=0.25,
                             ingest_revision='live'))
            for name, rev, status, score in [('old', 'old', 'ready', 0.2), ('high', 'live', 'ready', 0.5),
                                              ('low', 'live', 'ready', 0.49), ('failed', 'live', 'failed', 0.4),
                                              ('staged', 'next', 'failed', 0.4)]:
                db.add(Chunk(id=name, kb_id='k', document_id='doc', content='申请年假', quality_score=score,
                             vector_status=status, ingest_revision=rev, edited_by='original', hit_count=1))
        self.scope.extra['blocked'].add('blocked')

    def test_quality_scopes_aggregates_and_pages_match(self):
        self.seed_chunks()
        url = 'documents/chunks'
        stats = self.client.get(url + '/stats?governance=true').json()
        self.assertEqual((stats['total'], stats['low_quality'], stats['never_hit'], stats['failed']), (4, 2, 1, 1))
        first = self.client.get(url + '?issue=low_quality&size=1').json()
        self.assertEqual((first['total'], len(first['items'])), (2, 1))
        self.assertEqual(self.client.get(url + '?issue=never_hit').json()['items'][0]['id'], 'doc')
        self.assertEqual(self.client.get(url + '?issue=all&kb_id=other').json()['total'], 0)
        self.assertEqual(self.client.get(url + '/stats?governance=true&keyword=不存在').json()['total'], 0)
        self.assertEqual(self.client.get(url + '?issue=invalid').status_code, 422)
        self.scope.extra['tiers']['k'] = 2
        self.assertEqual(self.client.get(url + '?issue=all').json()['total'], 0)
        self.assertEqual(self.client.post(url + '/failed/retry-vector').status_code, 404)

    def test_retry_only_current_failed_chunk_without_overwriting_edits(self):
        self.seed_chunks()
        def retry(ident):
            return self.client.post(f'documents/chunks/{ident}/retry-vector')
        self.assertEqual(retry('staged').status_code, 404)
        self.assertEqual(retry('failed').status_code, 409)  # 关键词模式不能伪造向量成功
        with patch.object(settings, 'vector_store', 'milvus'), patch('app.services.chunk_edit.generate_embeddings') as embed, \
                patch('app.services.chunk_edit.get_vector_store') as store:
            self.assertEqual(retry('high').status_code, 409)
            embed.return_value = {'dense': [[0.3, 0.4]], 'sparse': [{}]}
            self.assertEqual(retry('failed').json()['vector_status'], 'failed')
            store.return_value.upsert.assert_not_called()
            embed.return_value = {'dense': [[0.3, 0.4]], 'sparse': [{2: 0.5}]}
            store.return_value.upsert.return_value = 0
            self.assertEqual(retry('failed').json()['vector_status'], 'failed')
            store.return_value.upsert.return_value = 1
            result = retry('failed').json()
            self.assertEqual((result['vector_status'], result['edited_by']), ('ready', 'original'))
            self.assertEqual(retry('failed').status_code, 409)
            self.assertEqual(store.return_value.upsert.call_count, 2)

    def create_connector(self, minutes=5):
        result = self.client.post('connectors', json=dict(name='本地', path=str(self.root), kb_id='k',
                                                         interval_minutes=minutes))
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def due(self, ident):
        with self.sessions.begin() as db:
            db.get(Connector, ident).next_sync_at = now() - timedelta(minutes=10)

    def test_schedule_overlap_and_execution_identity(self):
        ident = self.create_connector()['id']
        self.due(ident)
        def claim(_):
            with self.sessions.begin() as db:
                return sync_scheduler.claim_due(db, ident)
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = [run for run in pool.map(claim, [1, 2]) if run]
        self.assertEqual(len(runs), 1)
        with self.sessions() as db:
            self.assertEqual(db.get(TaskAuthority, runs[0].id).user_id, 'u')
            self.assertGreater(db.get(Connector, ident).next_sync_at, now())
        self.assertEqual(self.client.post(f'connectors/{ident}/sync').status_code, 409)
        self.due(ident)
        self.assertIsNone(claim(3))
        connectors.run_sync(ident, runs[0].id)
        history = self.client.get('connectors/sync-runs').json()
        self.assertEqual([(r['trigger_type'], r['status']) for r in history], [('scheduled', 'success')])
        with patch.object(connectors, 'launch_sync'):
            self.assertEqual(self.client.post(f'connectors/{ident}/sync').status_code, 202)
            self.due(ident)
            self.assertIsNone(claim(4))

    def test_schedule_pause_resume_disabled_and_revocation(self):
        row = self.create_connector(0)
        self.assertIsNone(row['next_sync_at'])
        ident = row['id']
        url = f'connectors/{ident}'
        self.assertEqual(self.client.patch(url, json={'interval_minutes': -1}).status_code, 422)
        self.assertTrue(self.client.patch(url, json={'interval_minutes': 3}).json()['next_sync_at'])
        self.assertIsNone(self.client.patch(url, json={'status': 'paused'}).json()['next_sync_at'])
        self.assertTrue(self.client.patch(url, json={'status': 'active'}).json()['next_sync_at'])
        with self.sessions.begin() as db:
            db.delete(db.get(ResourceGrant, 'grant'))
        self.due(ident)
        with patch.object(connectors, 'launch_sync') as launch:
            sync_scheduler.dispatch_due(Event())
            sync_scheduler.dispatch_due(Event())
            launch.assert_not_called()
        with self.sessions() as db:
            run = db.scalars(select(SyncRun)).one()
            self.assertEqual(run.status, 'failed')
            self.assertIn('权限', run.message)
            self.assertGreater(db.get(Connector, ident).next_sync_at, now())

    def test_archived_kb_cannot_run_and_legacy_schema_upgrades(self):
        ident = self.create_connector()['id']
        self.due(ident)
        with self.sessions.begin() as db:
            db.get(KnowledgeBase, 'k').status = 'archived'
        with self.sessions.begin() as db:
            self.assertIsNone(sync_scheduler.claim_due(db, ident))
        with self.engine.begin() as db:
            for col in ('scheduled_by', 'interval_minutes', 'next_sync_at', 'cron'):
                db.exec_driver_sql(f'ALTER TABLE connectors DROP COLUMN {col}')
            db.exec_driver_sql('ALTER TABLE sync_runs DROP COLUMN trigger_type')
        upgrade_ingest_schema(self.engine)
        upgrade_ingest_schema(self.engine)
        with self.sessions() as db:
            self.assertEqual(db.get(Connector, ident).interval_minutes, 0)
            self.assertEqual(db.scalars(select(SyncRun)).one().trigger_type, 'manual')

    def test_inference_validation_and_batch_persistence(self):
        url = 'models/runtime/embedding'
        self.assertEqual(self.client.put(url, json={'batch_size': 33}).status_code, 400)
        self.assertEqual(self.client.put(url, json={'batch_size': 3}).json()['batch_size'], 3)
        with self.sessions() as db:
            self.assertEqual(embedding_batch(db), 3)
        with patch('app.lm.embedding.generate_query_embedding') as generate:
            for vector, ok in [([0.1], False), ([0.0, 0.0], False), ([0.3, 0.7], True)]:
                generate.return_value = dict(dense=vector, sparse={1: 0.2})
                result = self.client.post(url + '/test', json={'query': '不记录测试文本'}).json()
                self.assertEqual(result['ok'], ok)
        with self.sessions() as db:
            self.assertNotIn('不记录测试文本', str(db.scalars(select(ModelChangeLog.detail)).all()))

    def test_reranking_uses_saved_policy_in_live_search_and_diagnostics(self):
        url = 'models/runtime/rerank'
        with self.sessions.begin() as db:
            db.add(Document(id='d', kb_id='k', title='制度', status='ready'))
            db.add(Chunk(id='c', document_id='d', kb_id='k', content='申请年假', search_text='申请年假'))
        request = SearchRequest(query='申请年假', rerank_enabled=True)
        with patch('app.services.rerank.get_reranker_model') as load:
            self.client.put(url, json={'enabled': False, 'batch_size': 7}).raise_for_status()
            with self.sessions() as db:
                self.assertFalse(retriever.search(db, request).rerank_applied)
            load.assert_not_called()
            self.client.put(url, json={'enabled': True, 'batch_size': 7}).raise_for_status()
            load.return_value.compute_score.return_value = [0.9]
            with self.sessions() as db:
                self.assertTrue(retriever.search(db, request).rerank_applied)
            self.assertEqual(load.return_value.compute_score.call_args.kwargs['batch_size'], 7)
            payload = {'query': '休假', 'passages': ['休假', '差旅']}
            self.assertFalse(self.client.post(url + '/test', json=payload).json()['ok'])
            load.return_value.compute_score.return_value = [0.8, 0.1]
            self.assertEqual(self.client.post(url + '/test', json=payload).json()['scores'], [0.8, 0.1])

    def test_alert_threshold_ack_recovery_and_recurrence(self):
        url = 'monitoring'
        with self.sessions.begin() as db:
            db.add(IngestJob(id='bad', status='failed'))
            db.add(IngestJob(id='old', status='failed', created_at=now() - timedelta(hours=2)))
        self.client.put(url + '/rules/ingest_failed', json={'threshold': 1, 'enabled': True}).raise_for_status()
        self.client.post(url + '/sample').raise_for_status()
        data = self.client.get(url).json()
        self.assertEqual(len(data['active']), 1)
        incident = data['active'][0]
        self.assertEqual(incident['peak'], 1)
        ack = f"{url}/alerts/{incident['id']}/ack"
        self.assertEqual(self.client.post(ack).status_code, 200)
        self.assertEqual(self.client.post(ack).status_code, 409)
        with self.sessions.begin() as db:
            self.assertFalse(monitoring.sample(db))
            db.get(IngestJob, 'bad').status = 'success'
        self.client.post(url + '/sample').raise_for_status()
        data = self.client.get(url).json()
        self.assertFalse(data['active'])
        self.assertEqual(data['history'][0]['acknowledged_by'], 'operator')
        self.assertEqual(data['history'][0]['close_reason'], 'recovered')
        with self.sessions.begin() as db:
            db.get(IngestJob, 'bad').status = 'failed'
        self.client.post(url + '/sample').raise_for_status()
        self.assertNotEqual(self.client.get(url).json()['active'][0]['id'], incident['id'])
        self.client.put(url + '/rules/ingest_failed', json={'threshold': 1, 'enabled': False}).raise_for_status()
        data = self.client.get(url + '?size=1').json()
        self.assertEqual((len(data['history']), data['total']), (1, 2))
        self.assertEqual(data['history'][0]['close_reason'], 'disabled')

    def test_latency_null_is_not_zero_and_missing_samples_are_not_recovery(self):
        with self.sessions.begin() as db:
            db.add(ChatSession(id='s', title='会话', user='u'))
            db.add(ChatMessage(id='answer', session_id='s', role='assistant', content='不应出现在告警', latency_ms=12000))
        self.client.post('monitoring/sample').raise_for_status()
        response = self.client.get('monitoring')
        self.assertNotIn('不应出现在告警', response.text)
        self.assertEqual(response.json()['active'][0]['metric'], 'latency')
        with self.sessions.begin() as db:
            db.get(ChatMessage, 'answer').created_at = now() - timedelta(hours=3)
        self.client.post('monitoring/sample').raise_for_status()
        result = self.client.get('monitoring').json()
        self.assertIsNone(next(m['value'] for m in result['metrics'] if m['metric'] == 'latency'))
        self.assertEqual(result['history'][0]['close_reason'], 'no_data')

    def test_management_permissions_are_independent(self):
        self.scope = AccessScope(user_id='r', kb_ids=[], extra={'permissions': ['overview'], 'tiers': {}})
        for path in ['monitoring', 'models/runtime/embedding', 'models/runtime/rerank', 'connectors']:
            self.assertEqual(self.client.get(path).status_code, 403)
        self.scope.extra['permissions'].append('monitor')
        self.assertEqual(self.client.get('monitoring').status_code, 200)
        self.assertEqual(self.client.get('models/runtime/embedding').status_code, 403)

    def test_cost_snapshots_rates_dept_and_unknowns(self):
        def price(i, o):
            self.client.put('billing/rate', json=dict(model='real', input_price=i, output_price=o)).raise_for_status()

        def save(ident, model, usage):
            total, inp, out = billing.parse_usage(usage)
            with self.sessions.begin() as db:
                db.add(ChatMessage(id=ident, session_id='s', role='assistant', content='private', token=total, model=model))
                billing.record_answer(db, ident, self.scope, model, total, (inp, out))

        with self.sessions.begin() as db:
            db.add(ChatSession(id='s', title='问答', user='operator'))
            db.add(DirectoryNode(id='dept', name='研发', code='dev', kind='org'))
            for row in db.scalars(select(Membership).filter_by(user_id='u')):
                row.main = False
            db.add(Membership(user_id='u', node_id='dept', main=True))
        save('before', 'real', dict(total_tokens=100))
        price(2, 10)
        save('split', 'real', dict(prompt_tokens=100, completion_tokens=80))
        save('total', 'real', dict(total_tokens=200))
        save('fallback', 'fallback-echo', {})
        save('none', 'none', {})
        save('missing', 'real', {})
        price(5, 5)
        save('same', 'real', dict(total_tokens=10))
        with self.sessions.begin() as db:
            db.get(DirectoryNode, 'dept').name = '新部门'
        response = self.client.get('billing?days=1')
        self.assertNotIn('private', response.text)
        data = response.json()
        self.assertEqual(data['summary'], dict(calls=5, tokens=490, unpriced=3, cost=0.00105))
        self.assertEqual(data['departments'][0]['name'], '研发')
        self.assertEqual(data['users'][0]['name'], 'operator')
        self.assertEqual(data['trend'][0]['cost'], 0.00105)
        self.assertIsNone(billing.parse_usage(dict(total_tokens=15, prompt_tokens=1, completion_tokens=9))[1])
        self.assertEqual(self.client.put('billing/rate', json=dict(model='bad', input_price=-1, output_price=0)).status_code, 422)

    def test_cron_timezone_invalid_and_retry_scope(self):
        self.assertEqual(sync_scheduler.next_due(datetime(2026, 12, 11, 1), 0, '0 9 * * 1-5'), datetime(2026, 12, 14, 1))
        ident = self.create_connector()['id']
        url = 'connectors/' + ident
        for expr in ['0 0 * *', '* * * * * *', '0 0 31 2 *', '99 0 * * *', '*/0 * * * *']:
            self.assertEqual(self.client.patch(url, json=dict(cron=expr)).status_code, 400, expr)
        self.assertEqual(self.client.patch(url, json=dict(cron='* * * * *', interval_minutes=2)).status_code, 400)
        changed = self.client.patch(url, json=dict(cron='30 8 * * 1-5')).json()
        self.assertEqual(changed['interval_minutes'], 0)
        self.assertTrue(changed['next_sync_at'])
        self.assertIsNone(self.client.patch(url, json={'status': 'paused'}).json()['next_sync_at'])
        self.assertEqual(self.client.patch(url, json={'status': 'active'}).json()['cron'], '30 8 * * 1-5')
        with self.sessions.begin() as db:
            db.add(SyncRun(id='bad', connector_id=ident, status='failed'))
        other = self.create_connector()['id']
        self.assertEqual(self.client.post(f'connectors/{other}/sync?retry_of=bad').status_code, 409)
        with patch.object(connectors, 'launch_sync'):
            retried = self.client.post(url + '/sync?retry_of=bad').json()
            self.assertEqual(retried['trigger_type'], 'retry')
            self.assertNotEqual(retried['id'], 'bad')
        self.scope.extra['tiers'].clear()
        self.assertEqual(self.client.post(url + '/sync?retry_of=bad').status_code, 403)

    def add_profile(self, kind):
        settings.retrieval_models_root = str(self.root)
        folder = self.root / 'weights'
        folder.mkdir(exist_ok=True)
        (folder / 'config.json').write_text('{}')
        body = dict(name='候选', folder='weights', dimension=2 if kind == 'embedding' else None)
        url = 'models/runtime/' + kind + '/profiles'
        self.assertEqual(self.client.post(url, json={**body, 'folder': '../outside'}).status_code, 422)
        response = self.client.post(url, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    def test_rerank_activate_checks_and_actual_binding(self):
        ident = self.add_profile('rerank')
        url = 'models/runtime/rerank'
        endpoint = url + '/profiles/' + ident
        with patch.object(profiles, 'load') as load:
            load.return_value.compute_score.return_value = [float('nan'), 0.3]
            self.assertEqual(self.client.post(endpoint + '/activate').status_code, 409)
            self.assertEqual(self.client.get(url).json()['profile'], 'default')
            load.return_value.compute_score.return_value = [0.9, 0.2]
            self.client.post(endpoint + '/activate').raise_for_status()
            self.assertEqual(self.client.get(url).json()['profile'], ident)
            result = self.client.post(url + '/test', json=dict(query='问', passages=['a', 'b'])).json()
            self.assertTrue(result['ok'])
            self.assertEqual(load.call_args.args[0].id, ident)
            self.assertEqual(self.client.delete(endpoint).status_code, 409)
            self.assertNotIn(str(self.root), self.client.get(url).text)

    def shadow(self):
        settings.vector_store = 'milvus'
        ident = self.add_profile('embedding')
        with self.sessions.begin() as db:
            db.add_all([Document(id='d', kb_id='k', title='线上', status='ready'),
                        Document(id='i', kb_id='k', title='回滚', status='inactive'),
                        Chunk(id='c', document_id='d', kb_id='k', content='内部'),
                        Chunk(id='old', document_id='i', kb_id='k', content='旧'),
                        Chunk(id='stage', document_id='d', kb_id='k', content='新', ingest_revision='stage')])
        self.enterContext(patch.object(vector_admin, 'launch', side_effect=vector_admin.execute))
        load = self.enterContext(patch.object(profiles, 'load')).return_value
        load.encode_queries.return_value = dict(dense=[[1, 0]], sparse=[{1: 1}])
        load.encode_documents.return_value = dict(dense=[[1, 0], [0, 1]], sparse=[{1: 1}, {2: 1}])
        store = self.enterContext(patch.object(vector_admin, 'get_vector_store')).return_value
        store.upsert.return_value = 2
        client = store._connect.return_value
        client.has_collection.return_value = False
        client.query.return_value = [{'count(*)': 2}]
        client.search.return_value = [[{'id': 'c'}]]
        client.describe_collection.return_value = {'fields': [dict(name='dense_vector', params={'dim': 2}),
                                                              dict(name='sparse_vector')]}
        client.get_collection_stats.return_value = {'row_count': 2}
        client.get_load_state.return_value = dict(state='Loaded')
        client.list_indexes.return_value = ['dense_vector', 'sparse_vector']
        client.describe_index.side_effect = lambda index_name, **kw: dict(field_name=index_name, state='Finished',
                    metric_type='IP' if index_name == 'sparse_vector' else 'COSINE', pending_index_rows=0)
        return ident, load, store

    def test_shadow_switch_includes_recoverable_versions_and_protects_active(self):
        ident, _, store = self.shadow()
        self.client.post('vectors/rebuild', json={'profile': ident}).raise_for_status()
        run = self.client.get('vectors/runs').json()[0]
        self.assertEqual(run['status'], 'success', run)
        self.assertEqual({row['chunk_id'] for row in store.upsert.call_args.args[0]}, {'c', 'old'})
        with self.sessions() as db:
            self.assertEqual(profiles.active(db).collection, run['collection'])
            self.assertEqual(profiles.active(db).id, ident)
        self.assertEqual(self.client.post('vectors/collections/' + run['collection'] + '/release').status_code, 409)
        self.assertEqual(self.client.post('vectors/collections/foreign/load').status_code, 404)
        self.assertEqual(self.client.get('models/runtime/embedding').json()['profile'], ident)
        self.assertEqual(self.client.get('workbench/overview').json()['models']['embedding'], '候选')
        self.assertEqual(self.client.delete('models/runtime/embedding/profiles/' + ident).status_code, 409)

    def test_shadow_failures_never_publish(self):
        ident, model, store = self.shadow()
        def build():
            response = self.client.post('vectors/rebuild', json={'profile': ident})
            self.assertEqual(response.status_code, 202, response.text)
            with self.sessions() as db:
                self.assertEqual(profiles.active(db).id, 'default')
                self.assertEqual(db.get(IndexRun, response.json()['id']).status, 'failed')
        model.encode_queries.return_value['dense'] = [[1]]
        build()
        store.upsert.assert_not_called()
        model.encode_queries.return_value['dense'] = [[1, 0]]
        store.upsert.return_value = 1
        build()
        store.upsert.return_value = 2
        store._connect.return_value.query.return_value = [{'count(*)': 1}]
        build()
        store._connect.return_value.query.return_value = [{'count(*)': 2}]
        def concurrent(*args):
            with self.sessions.begin() as db:
                profiles.note_write(db)
            return 2
        store.upsert.side_effect = concurrent
        build()
        def revoke(*args):
            with self.sessions.begin() as db:
                db.get(User, 'u').is_active = False
            return 2
        store.upsert.side_effect = revoke
        build()
        store._connect.return_value.drop_collection.assert_not_called()

    def test_shadow_expired_lease_and_duplicate(self):
        settings.vector_store = 'milvus'
        with patch.object(vector_admin, 'launch'):
            run = self.client.post('vectors/rebuild', json={}).json()
            self.assertEqual(self.client.post('vectors/rebuild', json={}).status_code, 409)
            with self.sessions.begin() as db:
                db.get(IndexRun, run['id']).lease_expires_at = now() - timedelta(seconds=10)
            self.assertEqual(self.client.get('vectors/runs').json()[0]['status'], 'failed')
            self.assertEqual(self.client.post('vectors/rebuild', json=dict(retry_of=run['id'])).status_code, 202)

    def test_global_permissions_and_model_switch_are_independent(self):
        self.assertIsNone(self.client.get('vectors').json()['connected'])
        self.assertEqual(self.client.post('vectors/rebuild', json={}).status_code, 409)
        self.scope = AccessScope(user_id='r', kb_ids=[], extra={'permissions': ['models'], 'tiers': {}})
        for url in ['vectors', 'vectors/runs', 'billing']:
            self.assertEqual(self.client.get(url).status_code, 403)
        settings.vector_store = 'milvus'
        self.scope.extra['permissions'] = ['vectors']
        self.assertEqual(self.client.post('vectors/rebuild', json={'profile': 'other'}).status_code, 403)
        self.assertEqual(self.client.post('monitoring/notify-test').status_code, 403)

    def test_webhook_dedup_recovery_and_backoff(self):
        settings.alert_webhook_url = 'https://test.invalid/secret'
        def sample(value):
            with self.sessions.begin() as db:
                monitoring.sample(db, force=True, measurements={'model': value})
        sample(1)
        sample(1)
        with patch.object(monitoring, 'send', return_value=False) as send:
            monitoring.deliver(self.sessions)
            monitoring.deliver(self.sessions)
            send.assert_called_once()
            self.assertNotIn('secret', str(send.call_args))
            self.assertEqual(send.call_args.args[0]['phase'], 'opened')
        with self.sessions.begin() as db:
            row = db.scalars(select(AlertDelivery)).one()
            self.assertEqual((row.status, row.attempts), ('pending', 1))
            row.due_at = now() - timedelta(seconds=1)
        with patch.object(monitoring, 'send', return_value=True) as send:
            monitoring.deliver(self.sessions)
            sample(0)
            monitoring.deliver(self.sessions)
            self.assertEqual([call.args[0]['phase'] for call in send.call_args_list], ['opened', 'recovered'])
        result = self.client.get('monitoring')
        self.assertNotIn('secret', result.text)
        self.assertEqual(result.json()['deliveries'], {'sent': 2})

    def test_db_outage_alert_does_not_require_db_and_recovers_once(self):
        settings.alert_webhook_url = 'https://test.invalid/private'
        watch = monitoring.DatabaseWatch()
        with patch.object(monitoring, 'send', side_effect=[False, True, True]) as send:
            for available in (True, False, False, False, True, True):
                watch.update(available)
        messages = [call.args[0] for call in send.call_args_list]
        self.assertEqual([m['phase'] for m in messages], ['opened', 'opened', 'recovered'])
        self.assertEqual(messages[0]['id'], messages[1]['id'])
        self.assertEqual(messages[1]['incident_id'], messages[2]['incident_id'])
        self.assertNotIn('private', str(messages))

    def test_milvus_inventory_is_scoped_and_failure_is_explicit(self):
        settings.vector_store = 'milvus'
        with patch('app.api.vectors.get_vector_store') as store:
            client = store.return_value._connect.return_value
            client.list_collections.return_value = ['someone_else', settings.milvus_collection]
            client.get_collection_stats.return_value = {'row_count': '42'}
            client.describe_collection.return_value = {'fields': [dict(name='dense_vector', params={'dim': '2'})]}
            client.get_load_state.return_value = {'state': 'Loaded'}
            response = self.client.get('vectors')
            self.assertNotIn('someone_else', response.text)
            row = response.json()['collections'][0]
            self.assertEqual((row['count'], row['dimension']), (42, 2))
            client.list_collections.side_effect = RuntimeError('internal location')
            response = self.client.get('vectors')
            self.assertIs(response.json()['connected'], False)
            self.assertNotIn('internal location', response.text)

    def test_cost_trend_utc8_midnight_and_missing_days(self):
        with self.sessions.begin() as db:
            db.add(ChatSession(id='chat', title='校验', user='test'))
            for i, stamp in enumerate([datetime(2026, 12, 13, 15, 59), datetime(2026, 12, 13, 16),
                                       datetime(2026, 12, 15, 16)]):
                db.add(ChatMessage(id=f'a{i}', role='assistant', content='text', model='m',
                                   token=10 + i, created_at=stamp, session_id='chat'))
        with patch('app.api.billing.today', return_value='2026-12-15'):
            rows = self.client.get('billing?days=3').json()['trend']
        self.assertEqual([r['tokens'] for r in rows], [10, 11, 0])
        self.assertEqual(rows[-1]['name'], '2026-12-15')
        self.assertTrue(all(r['cost'] is None for r in rows))
