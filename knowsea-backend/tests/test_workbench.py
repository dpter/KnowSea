"""工作台和文档版本回归。仅使用临时 SQLite 库及受管文件目录。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api.deps import current_scope
from app.core.auth import AccessScope
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.models import (ChatMessage, ChatSession, Document, DocumentPolicy, Feedback,
                           KnowledgeBase, MessageOrigin)
from app.lm import llm
from app.lm.registry import ResolvedModel
from app.main import app
from app.schemas.chat import ChatRequest
from app.schemas.retrieval import RetrievedChunk, SearchResponse
from app.services import chat
from app.services.query_understanding import QueryPlan


class WorkbenchTests(TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        engine = create_engine(f"sqlite:///{(temp / 'workbench.db').as_posix()}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add(KnowledgeBase(id='kb', name='知识库'))
        self.scope = AccessScope(username='u', user_id='u', is_admin=True)

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database, current_scope: lambda: self.scope}))
        self.enterContext(patch.multiple(settings, auth_enabled=False, vector_store='keyword', parser_backend='stub',
                                         allowed_upload_exts='.txt', minio_endpoint='', ingest_image_enrichment=False,
                                         upload_dir=str(temp / 'uploads'), llm_enabled=False))
        self.enterContext(patch('app.services.ingest.SessionLocal', self.sessions))
        self.client = TestClient(app, base_url='http://testserver/api/v1/')
        self.addCleanup(self.client.close)

    def test_source_publish_rollback_and_delete(self):
        first = self.client.post('knowledge-bases/kb/documents/upload', files={'files': ('first.txt', b'original content')})
        root = first.json()['items'][0]['document_id']
        path = f'documents/{root}'
        with self.sessions.begin() as db:
            db.add(DocumentPolicy(document_id=root, principals=['user:u']))
        self.assertEqual(self.client.get(path + '/source').content, b'original content')
        def upload(label, text):
            return self.client.post(path + '/versions', files={'file': ('second.txt', text)}, data={'version': label})
        self.assertEqual(upload('V1.0', b'other content').status_code, 409)
        self.assertEqual(upload('v2', b'original content').status_code, 409)
        result = upload('v2', b'updated documentation')
        self.assertEqual(result.status_code, 202, result.text)
        history = self.client.get(path + '/versions').json()
        self.assertEqual({d['version']: d['status'] for d in history}, {'V1.0':'inactive', 'v2':'ready'}, history)
        second = next(d['id'] for d in history if d['version'] == 'v2')
        with self.sessions() as db:
            self.assertEqual(db.get(DocumentPolicy, second).principals, ['user:u'])
        self.assertEqual(self.client.patch(path, json={'status':'ready'}).status_code, 200)
        self.assertEqual(self.client.get(f'documents/{second}').json()['status'], 'inactive')
        self.assertEqual(self.client.get(path + '/chunks').json()[0]['content'], 'original content')
        self.assertEqual(self.client.patch(path, json={'status':'inactive'}).status_code, 200)
        self.assertEqual(self.client.get(path + '/chunks').json(), [])
        self.assertEqual(self.client.patch(path, json={'status':'deleted'}).status_code, 200)
        self.assertEqual(self.client.get(path + '/source').status_code, 404)
        self.assertEqual(self.client.get('documents/manage').json()['total'], 1)
        self.assertEqual(self.client.get('knowledge-bases/kb/documents').json()['total'], 1)
        self.assertEqual(self.client.get('documents/chunks', params={'document_id':root}).json()['total'], 0)
        self.assertEqual(self.client.get('workbench/overview').json()['data']['文档总数'], '1')
        self.assertNotIn(root, [r['id'] for r in self.client.get('documents/recent').json()])

    def test_failed_replacement_keeps_original_live(self):
        first = self.client.post('knowledge-bases/kb/documents/upload', files={'files': ('first.txt', b'original text')})
        path = 'documents/' + first.json()['items'][0]['document_id']
        with patch('app.services.ingest.build_import_graph', side_effect=RuntimeError('test parsing failure')):
            result = self.client.post(path + '/versions', files={'file': ('second.txt', b'new text')}, data={'version': 'v2'})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(self.client.get(path).json()['status'], 'ready')
        self.assertIn('failed', [d['status'] for d in self.client.get(path + '/versions').json()])
        self.assertEqual(self.client.get(path + '/chunks').json()[0]['content'], 'original text')
