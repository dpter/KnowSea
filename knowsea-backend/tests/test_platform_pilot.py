"""临时库、虚构条款、真实 HTTP：不是业务验收数据。"""
import sqlite3
import time
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

import test_directory
import test_open_search_contract as contract
from app.core.config import settings
from app.db.leases import now
from app.db.models import ChatSession, Chunk, Document, DocumentPolicy, Feedback, User, IngestJob, ResourceGrant
from app.db.platform import Delegation, Evidence, Revision, TABLES
from app.db.platform_schema import upgrade_platform


class Migration(TestCase):
    def test_empty_legacy_repeat_and_rollback(self):
        for legacy in (False, True):
            engine = create_engine('sqlite://')
            if legacy:
                User.__table__.create(engine)
                with Session(engine) as db:
                    db.add(User(id='pilot', username='pilot', password_hash='unused'))
                    db.commit()
            upgrade_platform(engine)
            upgrade_platform(engine)
            self.assertTrue(all(inspect(engine).has_table(t.name) for t in TABLES))
            if legacy:
                with Session(engine) as db:
                    self.assertEqual(db.get(User, 'pilot').username, 'pilot')
            engine.dispose()
        broken = create_engine('sqlite://')
        with broken.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE content_revisions(id int)')
        with self.assertRaises(RuntimeError):
            upgrade_platform(broken)
        self.assertEqual(inspect(broken).get_table_names(), ['content_revisions'])
        broken.dispose()


Q = dict(domain='quality', query='AX10来料抽检数量是多少？')
OPS = ['search', 'answers', 'evidence', 'feedback']


class Pilot(TestCase):
    call = test_directory.DirectoryIntegration.call
    grant = test_directory.DirectoryIntegration.grant

    @classmethod
    def setUpClass(cls):
        contract.OpenSearchContractTests.setUpClass()

    def setUp(self):
        test_directory.DirectoryIntegration.setUp(self)
        self.enterContext(patch.multiple(settings, platform_enabled=True, platform_open=True,
            platform_answers=True, app_env='test', database_url='sqlite://', upload_dir=self.uploads,
            parser_backend='stub', allowed_upload_exts='.txt', minio_endpoint='', ingest_image_enrichment=False,
            context_enrichment_enabled=False, langfuse_enabled=False, retrieval_min_quality=0, llm_enabled=False))
        self.enterContext(patch('app.services.ingest.SessionLocal', self.sessions))
        self.grant('user:a', 'owner', 'other')
        self.grant('user:b', 'read', 'other')
        self.binding = dict(code='quality', kb_id='other', answer_mode='clauses')
        self.client_data = dict(code='qms', name='质量工作台', members=['b', 'a'], quota=200)
        self.call('PUT', '/platform/domains', self.binding)
        self.call('PUT', '/platform/applications', self.client_data)
        self.permissions()
        self.token = self.ticket()

    def ticket(self, who='b', code='qms'):
        return self.call('POST', '/platform/delegations/' + code, who=who)['token']

    def permissions(self, ops=OPS, until='2099-12-31', code='qms'):
        self.call('PUT', '/platform/grants', dict(app=code, domain='quality', operations=ops, valid_to=until))

    def api(self, path='search', body=Q, status=200, token=None, key=None):
        headers = {'Authorization': 'Bearer ' + (self.token if token is None else token)}
        if key:
            headers['Idempotency-Key'] = key
        res = self.client.request('GET' if path.startswith('evidence/') else 'POST', '/open/v1/' + path,
                                  headers=headers, json=body if not path.startswith('evidence/') else None)
        self.assertEqual(res.status_code, status, res.text)
        data = res.json()
        if path == 'search' or status != 200:
            contract.OpenSearchContractTests.response_validators[status].validate(data)
        else:
            name = {'answers': 'Answer', 'feedback': 'Accepted', 'evidence': 'Evidence'}[path.split('/')[0]]
            spec = contract.OpenSearchContractTests.spec
            contract.Draft202012Validator(spec).evolve(schema=spec['components']['schemas'][name]).validate(data)
        self.assertEqual(data['request_id'], res.headers['X-Request-ID'])
        return data

    def search(self):
        return self.call('POST', '/retrieval/search', dict(query=Q['query'], knowledge_base_ids=['other'],
                         top_k=5, rerank_enabled=False, expand_context=False), 'b')['chunks']

    def chat(self, query=Q['query'], status=200):
        return self.call('POST', '/chat/completions', dict(question=query, knowledge_base_ids=['other']), 'b', status)

    def upload(self, n=8, previous=None, version='V1', text=None, **meta):
        file = ('quality.txt', (text or f'AX10来料抽检数量为{n}件。').encode())
        path = f'/documents/{previous}/versions' if previous else '/knowledge-bases/other/documents/upload'
        res = self.client.post('/api/v1' + path, files={'file' if previous else 'files': file},
            data=dict(version=version, **meta), headers={'Authorization': 'Bearer ' + self.tokens['a']})
        self.assertEqual(res.status_code, 202, res.text)
        doc = (res.json() if previous else res.json()['items'][0])['document_id']
        rows = self.call('GET', '/platform/revisions')
        self.assertTrue(rows, self.call('GET', f'/documents/{doc}/jobs/latest'))
        self.assertEqual(rows[0]['document_id'], doc)
        return rows[0]

    def decide(self, row, action='approve', status=200, who='a'):
        return self.call('POST', '/platform/revisions/' + row['id'], dict(action=action, reason='复核模拟规程'), who, status)

    def test_dual_publication(self):
        first = self.upload()
        self.assertFalse(self.api()['results'])
        self.assertFalse(self.search())
        self.decide(first, who='b', status=403)
        self.decide(first)
        self.decide(first, status=409)
        result = self.api(key='once')
        self.assertEqual(self.api(key='once'), result)
        self.assertEqual([c['content'] for c in self.search()], [r['snippet'] for r in result['results']])
        ref = result['results'][0]['ref']
        self.assertEqual(self.api('evidence/' + ref)['evidence'], result['results'][0])
        answer = self.api('answers')
        self.assertIn('8件', answer['answer'])
        self.assertEqual(answer['citations'][0]['version'], 'V1')
        self.api('evidence/' + answer['citations'][0]['ref'])
        with self.sessions() as db:
            self.assertFalse(db.scalar(select(ChatSession)))
            self.assertEqual({e.role for e in db.scalars(select(Evidence).filter_by(call_id=answer['request_id']))},
                             {'candidate', 'used', 'cited'})
        self.assertIn('8件', self.chat()['answer'])
        new = self.upload(12, first['document_id'], 'V2')
        self.assertIn('8件', new['before'])
        self.assertIn('8件', self.api('answers')['answer'])
        self.decide(new)
        self.assertIn('12件', self.chat()['answer'])
        self.assertIn('12件', self.api('answers')['answer'])
        self.api('evidence/' + ref, status=403)
        self.api(key='once', status=403)
        self.decide(new, 'withdraw')
        self.assertFalse(self.api()['results'])
        self.assertFalse(self.search())
        self.assertTrue(self.chat()['refused'])
        self.assertEqual(self.api('answers')['outcome'], 'insufficient')

    def test_edit_reingest_and_history(self):
        first = self.upload()
        self.decide(first)
        before = self.chat()
        ref = self.api()['results'][0]['ref']
        chunk = self.search()[0]['chunk_id']
        saved = self.call('PATCH', '/documents/chunks/' + chunk, {'content': 'AX10来料抽检数量为11件。'})
        self.assertTrue(saved['pending_review'])
        self.assertIn('8件', self.chat()['answer'])
        self.decide(self.call('GET', '/platform/revisions')[0])
        self.api('evidence/' + ref, status=403)
        history = self.call('GET', '/chat/sessions/' + before['session_id'] + '/messages', who='b')
        self.assertNotIn('8件', str(history))
        self.assertIn('11件', self.chat()['answer'])
        self.call('POST', '/documents/' + first['document_id'] + '/retry')
        new = self.call('GET', '/platform/revisions')[0]
        self.assertEqual(new['source'], 'reingest')
        self.decide(new, 'reject')
        self.assertIn('11件', self.api('answers')['answer'])

    def test_feedback_and_scope(self):
        self.decide(self.upload())
        result = self.api()
        ref = result['results'][0]['ref']
        report = dict(request_id=result['request_id'], event_id='check', kind='correct')
        other = self.ticket('a')
        self.api('evidence/' + ref, status=403, token=other)
        self.api('feedback', report, 403, other)
        self.call('PUT', '/platform/applications', dict(self.client_data, code='other_app'))
        self.permissions(code='other_app')
        other = self.ticket(code='other_app')
        self.api('evidence/' + ref, status=403, token=other)
        self.api('feedback', report, 403, other)
        self.assertEqual(self.api('feedback', report), self.api('feedback', report))
        self.api('feedback', dict(report, kind='miss'), 422)
        with self.sessions() as db:
            self.assertEqual(db.scalars(select(Feedback)).one().status, 'pending')
        self.grant('user:b', 'ask', 'other')
        self.api(status=403)
        self.api('feedback', report, 403)
        self.api('evidence/' + ref, status=403)
        self.assertEqual(self.api('answers')['citations'], [])
        self.assertEqual(self.chat()['retrieved'], [])
        self.assertEqual(self.search(), [])
        self.grant('user:b', 'deny', 'other')
        self.api('answers', status=403)
        self.chat(status=403)

    def test_contract_limits_and_pause(self):
        self.api(token=self.tokens['b'], status=401)
        self.api(body=dict(Q, query='  '), status=422)
        self.api(body=dict(Q, employee='b'), status=422)
        self.api(body=dict(Q, domain='absent'), status=403)
        with patch.object(settings, 'platform_open', False):
            self.api(status=503)
        with patch.object(settings, 'platform_answers', False):
            self.api('answers', status=503)
        self.call('PUT', '/platform/applications', dict(self.client_data, quota=1))
        self.api(status=401)
        self.token = self.ticket()
        data = self.api(key='one')
        self.assertEqual(data, self.api(key='one'))
        self.api(key='one', body=dict(Q, query='different'), status=422)
        self.api(status=429)
        usage = self.call('GET', '/platform/usage?app=qms&domain=quality')
        self.assertGreater(usage['errors'], 0)
        self.assertEqual(usage['known_cost'], 0)
        self.assertNotIn(Q['query'], str(usage))
        self.assertEqual(self.call('GET', '/platform/usage?request_id=' + data['request_id'])['count'], 1)
        self.call('PUT', '/platform/applications', dict(self.client_data, active=False))
        self.api(status=403)
        self.decide(self.upload())
        self.assertTrue(self.search())

    def test_grants_and_expiry(self):
        self.call('GET', '/platform/catalog', who='b', status=403)
        self.call('GET', '/platform/catalog')
        self.grant('user:a', 'owner', 'kb')
        self.call('PUT', '/platform/domains', dict(code='legacy', kb_id='kb'), status=409)
        self.call('PUT', '/platform/domains', dict(self.binding, active=False))
        self.api(status=403)
        self.call('PUT', '/platform/domains', self.binding)
        for ops, until in [([], '2099-01-01'), (OPS, '2001-01-01')]:
            self.permissions(ops, until)
            self.api(status=403, token=self.ticket())
        self.permissions()
        self.token = self.ticket()
        self.decide(self.upload())
        with self.sessions.begin() as db:
            doc = db.scalar(select(Document).filter_by(kb_id='other'))
            db.add(DocumentPolicy(document_id=doc.id, principals=['user:a']))
        self.assertFalse(self.api()['results'])
        self.assertFalse(self.search())
        with self.sessions.begin() as db:
            for row in db.scalars(select(Delegation)):
                row.expires = now() - timedelta(seconds=1)
        self.api(status=401)

    def test_failures_and_conflicts(self):
        v1 = self.upload()
        self.decide(v1)
        bad = self.upload(12, v1['document_id'], 'V2')
        with self.sessions.begin() as db:
            db.scalar(select(Chunk).filter_by(ingest_revision=bad['id'])).vector_status = 'failed'
        self.decide(bad, status=409)
        self.assertIn('8件', self.api('answers')['answer'])
        self.decide(bad, 'reject')
        self.decide(self.upload(13))
        for question, state in [(Q['query'], 'conflict'), ('抽检数量是多少？', 'clarify'),
                                ('ZX来料抽检数量是多少？', 'insufficient')]:
            self.assertEqual(self.api('answers', dict(Q, query=question))['outcome'], state)
            self.assertEqual(self.chat(question)['refuse_reason'], state)
        with patch('app.services.clauses.extract', side_effect=RuntimeError('offline')):
            self.api('answers', status=503)
        self.assertTrue(self.api()['results'])
        with patch('app.services.retrieval.retriever.search', side_effect=RuntimeError('offline')):
            self.api(status=503)

    def test_permission_matrix_40_per_entry(self):
        """5 种资源策略 × 4 种文档限制 × 2 类操作。每个格子走两个真实入口。"""
        first = self.upload()
        self.decide(first)
        count = 0
        for tier in ('read', 'ask', 'deny', 'expired', 'group_deny'):
            for restriction in ('visible', 'list', 'level', 'expired'):
                with self.sessions.begin() as db:
                    doc = db.get(Document, first['document_id'])
                    grant = db.scalar(select(ResourceGrant).filter_by(principal='user:b', kb_id='other'))
                    grant.tier = tier if tier in ('read', 'ask', 'deny') else 'read'
                    grant.valid_to = '2000-01-01' if tier == 'expired' else None
                    db.merge(ResourceGrant(id='all-quality', principal='all', kb_id='other',
                             tier='deny' if tier == 'group_deny' else 'read',
                             valid_to=None if tier == 'group_deny' else '2000-01-01'))
                    doc.security_level = '机密' if restriction == 'level' else '内部'
                    doc.valid_to = '2000-01-01' if restriction == 'expired' else None
                    db.merge(DocumentPolicy(document_id=doc.id, principals=[] if restriction == 'list' else ['user:b']))
                for operation in ('search', 'answers'):
                    with self.subTest(tier=tier, document=restriction, operation=operation):
                        count += 1
                        allowed = tier == 'read' or (tier == 'ask' and operation == 'answers')
                        visible = allowed and restriction == 'visible'
                        ext = self.api(operation, status=200 if allowed else 403)
                        if operation == 'search':
                            internal = self.search()
                            self.assertEqual(bool(internal), visible)
                            self.assertEqual(bool(ext.get('results')), visible)
                        else:
                            internal = self.chat(status=200 if allowed else 403)
                            self.assertEqual('8件' in internal.get('answer', ''), visible)
                            self.assertEqual('8件' in ext.get('answer', ''), visible)
                            if tier == 'ask':
                                self.assertFalse(ext['citations'] or internal['citations'] or internal['retrieved'])
        self.assertEqual(count, 40)

    def test_publication_matrix_20_per_entry(self):
        stages = []

        def verify(step, quantity):
            with self.subTest(step=step):
                rows = self.search()
                snippets = self.api()['results']
                expected = [] if quantity is None else [f'AX10来料抽检数量为{quantity}件。']
                self.assertEqual([r['snippet'] for r in snippets], expected)
                self.assertEqual([r['content'] for r in rows], expected)
                stages.append(step)

        verify('空库', None)
        first = self.upload()
        verify('首版待审', None)
        self.decide(first, who='b', status=403)
        verify('越权审批拒绝', None)
        self.decide(first)
        verify('首版生效', 8)
        self.decide(first, status=409)
        verify('重复审批', 8)
        self.call('PATCH', '/documents/' + first['document_id'], {'status': 'inactive'}, status=409)
        verify('直接切换被阻止', 8)
        second = self.upload(9, first['document_id'], 'V2')
        verify('换版暂存', 8)
        self.decide(second, 'reject')
        verify('换版驳回', 8)
        self.decide(second, status=409)
        verify('驳回后乱序批准', 8)
        third = self.upload(10, first['document_id'], 'V3')
        verify('另提版本', 8)
        fourth = self.upload(11, first['document_id'], 'V4')
        verify('更新候选覆盖旧候选', 8)
        self.decide(third, status=409)
        verify('过时候选无法发布', 8)
        self.decide(fourth)
        verify('新版发布', 11)
        self.decide(first, 'withdraw', status=409)
        verify('撤回旧版冲突', 11)
        chunk = self.search()[0]['chunk_id']
        self.call('PATCH', '/documents/chunks/' + chunk, {'content': 'AX10来料抽检数量为12件。'})
        verify('手工修订待审', 11)
        edit = self.call('GET', '/platform/revisions')[0]
        self.decide(edit)
        verify('同文档切换修订', 12)
        self.call('POST', '/documents/' + fourth['document_id'] + '/retry')
        verify('重新入库待审', 12)
        pending = self.call('GET', '/platform/revisions')[0]
        self.decide(edit, 'withdraw')
        verify('撤回当前版', None)
        self.decide(pending, status=409)
        verify('撤回后迟到审批', None)
        self.decide(edit, 'withdraw', status=409)
        verify('重复撤回不复活', None)
        self.assertEqual(len(set(stages)), 20)

    def test_typed_facts_and_stream(self):
        self.decide(self.upload(text='AX10检验日期为2026-12-15。AX10检验费用为15.60元。AX10复检周期为3件。AX10交付日期为2026-02-30。'))
        for metric, fact in [('检验日期', '2026-12-15'), ('检验费用', '15.60元'), ('复检周期', None), ('交付日期', None)]:
            question = 'AX10' + metric + '是多少？'
            ans = self.api('answers', dict(Q, query=question))
            internal = self.chat(question)
            if fact:
                self.assertIn(fact, ans['answer'])
                self.assertIn(fact, internal['answer'])
            else:
                self.assertEqual(ans['outcome'], 'insufficient')
                self.assertTrue(internal['refused'])
        result = self.client.post('/api/v1/chat/completions/stream', headers={'Authorization':'Bearer ' + self.tokens['b']},
                                  json=dict(question='AX10检验费用是多少？', knowledge_base_ids=['other']))
        self.assertEqual(result.status_code, 200)
        self.assertIn('15.60', result.text)

    def test_recovery_drill(self):
        from app.services import access, ingest, job_resume
        start = time.perf_counter()
        first = self.upload()
        self.decide(first)
        with self.sessions.begin() as db:
            doc = db.get(Document, first['document_id'])
            job = ingest.enqueue(db, doc, 'a', actor=access.resolve(db, db.get(User, 'a')))
            job.status, job.execution_id, job.lease_expires_at = 'running', 'lost', now() - timedelta(seconds=60)
            db.add(Chunk(id='unfinished', kb_id='other', document_id=doc.id, ingest_revision='lost',
                         block_type='text', block_order=0, vector_status='pending', content='未完成'))
        with self.sessions() as db:
            pending = job_resume.collect_resumable_jobs(db)
            self.assertEqual(pending, [(job.id, doc.id, ['unfinished'])])
        ingest.process_document(job.id, doc.id)
        self.assertIn('8件', self.api('answers')['answer'])
        self.decide(self.call('GET', '/platform/revisions')[0], 'reject')
        self.decide(first, 'withdraw')
        with TemporaryDirectory() as tmp:
            src = self.sessions.kw['bind'].url.database
            backup, restored = Path(tmp, 'backup.db'), Path(tmp, 'restored.db')
            from contextlib import closing
            for source, target in [(src, backup), (backup, restored)]:
                with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
                    a.backup(b)
            engine = create_engine('sqlite:///' + restored.as_posix())
            try:
                upgrade_platform(engine)
                with Session(engine) as db:
                    self.assertEqual(db.get(Revision, first['id']).status, 'withdrawn')
                    self.assertEqual(db.get(Document, doc.id).status, 'inactive')
                    self.assertIsNone(db.scalar(select(Revision).filter_by(status='live')))
                    self.assertEqual(db.get(IngestJob, job.id).status, 'success')
                with patch.object(settings, 'platform_open', False):
                    self.api(status=503)
            finally:
                engine.dispose()
        print(f'本地中断、重入库、撤回和恢复演练总时长 {time.perf_counter()-start:.3f}s；核验的撤回记录缺失 0')

    def test_concurrent_replay_ask_only_application_and_audit(self):
        from concurrent.futures import ThreadPoolExecutor
        self.decide(self.upload())
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: self.api(key='concurrent'), range(4)))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(self.call('GET', '/platform/usage?app=qms')['count'], 1)
        self.permissions(['answers'])
        self.token = self.ticket()
        self.assertFalse(self.api('answers')['citations'])
        self.api(status=403)
        invalid = self.api(body={'query': '敏感正文不落库'}, status=422)
        report = self.call('GET', '/platform/usage?request_id=' + invalid['request_id'])
        self.assertEqual(report['records'][0]['status'], 422)
        self.assertNotIn('敏感正文', str(report))

    def test_open_search_rechecks_release_after_slow_recall(self):
        from app.services.retrieval import retriever
        first = self.upload()
        self.decide(first)
        search = retriever.search

        def recall(*args, **kwargs):
            result = search(*args, **kwargs)
            self.decide(first, 'withdraw')
            return result

        with patch.object(retriever, 'search', side_effect=recall):
            self.api(status=403)
        self.assertFalse(self.api()['results'])

    def test_failed_rebuild_and_out_of_order_review(self):
        first = self.upload()
        self.decide(first)
        with patch('app.services.ingest.build_import_graph', side_effect=TimeoutError()):
            self.call('POST', '/documents/' + first['document_id'] + '/retry')
        latest = self.call('GET', '/documents/' + first['document_id'] + '/jobs/latest')
        self.assertEqual(latest['status'], 'failed')
        self.assertIn('8件', self.chat()['answer'])
        self.assertIn('8件', self.api('answers')['answer'])
        candidate = self.upload(12, first['document_id'], 'V2')
        with self.sessions.begin() as db:
            db.add(DocumentPolicy(document_id=first['document_id'], principals=['user:a']))
        self.decide(candidate, status=409)
        self.assertFalse(self.api()['results'])
        self.assertFalse(self.search())
