"""普通持久化部署的回归边界。临时业务库，不连接部署方数据库、向量库或模型。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

import test_directory
from app.core.config import Settings, settings
from app.db.base import init_db
from app.db.models import AccessEvent, Chunk, Document, ResourceGrant, User
from app.db.platform import Application, Domain, Grant, Revision, TABLES
from app.db.platform_schema import platform_enabled, preflight, upgrade_platform
from app.services import chat


class PlatformMigration(TestCase):
    def test_defaults_and_guard(self):
        defaults = Settings.model_fields
        self.assertTrue(defaults['platform_enabled'].default)
        for key in ('platform_open', 'platform_answers', 'platform_quality_demo'):
            self.assertFalse(defaults[key].default)
        for dialect in ('mysql+pymysql', 'postgresql+psycopg', 'sqlite'):
            with patch.multiple(settings, app_env='prod', platform_enabled=True, auth_enabled=True,
                                database_url=dialect + '://', vector_store='milvus'):
                self.assertTrue(platform_enabled())
                with patch.object(settings, 'auth_enabled', False):
                    self.assertFalse(platform_enabled())

    def test_restart_keeps_existing_data_and_grants(self):
        temp = self.enterContext(TemporaryDirectory())
        url = 'sqlite:///' + Path(temp, 'platform.db').as_posix()
        engine = create_engine(url)
        self.addCleanup(engine.dispose)
        self.enterContext(patch.multiple(settings, database_url=url, vector_store='keyword',
                                         auth_enabled=True, platform_enabled=True))
        self.enterContext(patch('app.db.base.engine', engine))
        with patch.object(settings, 'platform_enabled', False):
            init_db()
        self.assertFalse(inspect(engine).has_table('knowledge_domains'))
        with Session(engine) as db:
            db.add_all([User(id='employee', username='employee', password_hash='unchanged'),
                        Document(id='old', kb_id='old-kb', title='原有资料', status='ready'),
                        ResourceGrant(id='r', kb_id='old-kb', principal='user:employee', tier='read')])
            db.commit()
        init_db()
        with Session(engine) as db:
            self.assertIsNone(db.scalar(select(Domain)))
            db.add_all([Domain(code='manual', kb_id='empty'), Application(code='service', name='客服', members=[], quota=10),
                        Grant(app='service', domain='manual', operation='search', valid_to='2099-01-01')])
            db.commit()
        engine.dispose()
        init_db()
        self.assertTrue(all(inspect(engine).has_table(table.name) for table in TABLES))
        with Session(engine) as db:
            self.assertEqual(db.get(User, 'employee').password_hash, 'unchanged')
            self.assertEqual(db.get(Document, 'old').title, '原有资料')
            self.assertEqual(db.get(ResourceGrant, 'r').tier, 'read')
            self.assertEqual(db.get(Domain, 'manual').answer_mode, 'rag')
            self.assertEqual(db.get(Application, 'service').quota, 10)
            self.assertIsNotNone(db.get(Grant, ('service', 'manual', 'search')))
        for setting in ('auth_enabled', 'platform_enabled'):
            with patch.object(settings, setting, False), self.assertRaisesRegex(RuntimeError, '已有受控知识域'):
                preflight(engine)

    def test_legacy_domains_keep_clauses_mode(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE knowledge_domains (code VARCHAR(32) PRIMARY KEY, '
                                 'kb_id VARCHAR(64) NOT NULL, active BOOLEAN, epoch INTEGER, UNIQUE (kb_id))')
            conn.exec_driver_sql("INSERT INTO knowledge_domains VALUES ('old', 'kb', 1, 3)")
        upgrade_platform(engine)
        upgrade_platform(engine)
        with Session(engine) as db:
            db.add(Domain(code='new', kb_id='new-kb'))
            db.commit()
            self.assertEqual(db.get(Domain, 'old').answer_mode, 'clauses')
            self.assertEqual(db.get(Domain, 'new').answer_mode, 'rag')


class PlatformWorkflows(TestCase):
    call = test_directory.DirectoryIntegration.call
    grant = test_directory.DirectoryIntegration.grant

    def setUp(self):
        test_directory.DirectoryIntegration.setUp(self)
        self.enterContext(patch.multiple(settings, platform_enabled=True, platform_open=False,
            platform_answers=False, platform_quality_demo=False, app_env='prod', database_url='sqlite://',
            upload_dir=self.uploads, parser_backend='stub', allowed_upload_exts='.txt', minio_endpoint='',
            ingest_image_enrichment=False, context_enrichment_enabled=False, langfuse_enabled=False,
            retrieval_min_quality=0, llm_enabled=False, query_understanding_enabled=False))
        self.enterContext(patch('app.services.ingest.SessionLocal', self.sessions))
        self.enterContext(patch('app.services.chat.resolve'))
        self.enterContext(patch('app.services.chat.llm_available', return_value=False))
        self.grant('user:a', 'owner', 'other')
        self.grant('user:b', 'read', 'other')
        self.binding = dict(code='manual', kb_id='other')
        self.call('PUT', '/platform/domains', self.binding)

    def publish(self):
        response = self.client.post('/api/v1/knowledge-bases/other/documents/upload',
            files={'files': ('manual.txt', '售后服务期限为三年。'.encode())}, data={'version': 'V1'},
            headers={'Authorization': 'Bearer ' + self.tokens['a']})
        self.assertEqual(response.status_code, 202, response.text)
        candidate, = self.call('GET', '/platform/revisions')
        self.assertEqual(self.call('GET', '/platform/status')['pending'], 1)
        self.call('POST', '/platform/revisions/' + candidate['id'], dict(action='approve', reason='确认'))
        return candidate

    def test_status_without_external_services_and_immutable_rag_domain(self):
        self.assertTrue(self.call('GET', '/auth/me')['platform'])
        status = self.call('GET', '/platform/status')
        self.assertEqual(status, dict(database='sqlite', vector_store='keyword', open=False, answers=False,
            quality_demo=False, domains=1, applications=0, pending=0, calls=0))
        for path in ('/platform/status', '/platform/domains', '/platform/catalog', '/platform/usage'):
            self.call('GET', path, who='b', status=403)
        self.assertEqual(self.client.post('/open/v1/search', json={}).status_code, 503)
        self.assertEqual(self.call('GET', '/platform/domains')[0]['answer_mode'], 'rag')
        self.call('PUT', '/platform/domains', dict(self.binding, answer_mode='clauses'), status=409)
        self.call('PUT', '/platform/applications', dict(code='help', name='售后', members=['b'], quota=12))
        grant = dict(app='help', domain='manual', operations=['search'], valid_to='2099-01-01')
        self.call('PUT', '/platform/grants', grant)
        self.call('PUT', '/platform/grants', dict(grant, operations=['answers']), status=400)
        self.assertEqual(self.call('GET', '/platform/catalog')['grants'][0]['operation'], 'search')
        self.call('POST', '/platform/delegations/help', who='b', status=403)

    def test_revoke_during_rag_generation_does_not_emit_answer(self):
        candidate = self.publish()
        body = dict(question='售后服务期限', knowledge_base_ids=['other'])
        normal = self.call('POST', '/chat/completions', body, who='b')
        self.assertIn('三年', normal['answer'])
        def withdraw(question, chunks):
            self.call('POST', '/platform/revisions/' + candidate['id'], dict(action='withdraw', reason='已废止'))
            return chat.Generation('旧版三年', False, None, chunks, 'mock')
        with patch.object(chat, 'answer_from_chunks', side_effect=withdraw):
            stream = self.client.post('/api/v1/chat/completions/stream', json=body,
                headers={'Authorization': 'Bearer ' + self.tokens['b']})
        self.assertNotIn('三年', stream.text)
        self.assertIn('error', stream.text)
        messages = self.call('GET', '/chat/sessions/' + normal['session_id'] + '/messages', who='b')
        self.assertNotIn('三年', str(messages))

    def test_vector_edit_failure_keeps_live_version_and_cleans_only_candidate(self):
        first = self.publish()
        with self.sessions() as db:
            old = db.scalar(select(Chunk.id).filter_by(ingest_revision=first['id']))
        path, body = '/documents/chunks/' + old, {'content': '售后服务期限为五年。'}
        with patch.multiple(settings, vector_store='milvus', embedding_dim=2, milvus_hybrid=True), \
                patch('app.services.profiles.docs', return_value={'dense': [[1., 0.]], 'sparse': [{1: 1.}]}), \
                patch('app.integrations.vectorstores.get_vector_store') as factory:
            store = factory.return_value
            store.upsert.return_value = 0
            self.call('PATCH', path, body, status=409)
            failed_id = store.upsert.call_args.args[0][0]['chunk_id']
            self.assertNotEqual(failed_id, old)
            store.delete_chunks.assert_called_once_with([failed_id])
            with self.sessions() as db:
                self.assertIsNone(db.get(Chunk, failed_id))
                self.assertIsNone(db.scalar(select(Revision).filter_by(status='pending')))
                self.assertIsNone(db.scalar(select(AccessEvent).filter_by(action='chunk.update')))
            store.upsert.return_value = 1
            self.assertTrue(self.call('PATCH', path, body)['pending_review'])
            new_id = store.upsert.call_args.args[0][0]['chunk_id']
            with self.sessions() as db:
                self.assertEqual(db.get(Chunk, new_id).vector_id, new_id)
                self.assertEqual(db.get(Document, first['document_id']).active_revision, first['id'])
                self.assertIn('三年', db.get(Chunk, old).content)
                self.assertIn('五年', db.get(Chunk, new_id).content)
                self.assertEqual(len(db.scalars(select(AccessEvent).filter_by(action='chunk.update')).all()), 1)
