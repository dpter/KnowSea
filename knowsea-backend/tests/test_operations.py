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
from app.services import billing, connectors
from app.db.models import Membership, DirectoryNode
from app.services.access import bootstrap, resolve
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
            db.commit()
            self.scope = resolve(db, db.get(User, 'u'))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {current_scope: lambda: self.scope, get_db: database}))
        self.enterContext(patch.multiple(settings, milvus_metric_type='COSINE', auth_enabled=True, vector_store='keyword', rerank_enabled=True,
                                         connector_allowed_roots=str(self.root), embedding_dim=2, milvus_hybrid=True))
        self.enterContext(patch.object(connectors, 'SessionLocal', self.sessions))
        self.client = TestClient(app, base_url='http://testserver/api/v1/')
        self.addCleanup(self.client.close)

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
