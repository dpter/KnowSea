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
                           KnowledgeBase, MessageOrigin, Favorite)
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

    def seed_session(self):
        with self.sessions.begin() as db:
            db.add(ChatSession(id='s', title='提问', user='u'))
            db.add(ChatMessage(id='q', session_id='s', role='user', content='你好', turn_no=1))
            db.add(ChatMessage(id='a', session_id='s', role='assistant', content='答案关键字', turn_no=1,
                               feedback='like'))

    def test_sessions_favorites_and_soft_delete(self):
        self.seed_session()
        path = 'chat/sessions/s'
        star = path + '/favorites/a?enabled=true'
        self.scope = AccessScope(username='u')
        self.assertEqual(self.client.patch(path, json={'title': '  更名  '}).json()['title'], '更名')
        self.assertEqual(self.client.patch(path, json={'title': '  '}).status_code, 400)
        for term in ('更名', '你好', '关键字'):
            self.assertEqual(self.client.get('chat/sessions/page', params={'keyword': term}).json()['total'], 1)
        for _ in range(2):
            self.assertEqual(self.client.put(star).status_code, 200)
        self.assertEqual(self.client.get('chat/favorites').json()['total'], 1)
        msg = self.client.get(path + '/messages').json()[-1]
        self.assertEqual((msg['favorite'], msg['feedback']), (True, 'like'))
        self.assertEqual(self.client.put(path + '/favorites/q?enabled=true').status_code, 404)
        self.scope = AccessScope(username='v')
        self.assertEqual(self.client.get('chat/favorites').json()['total'], 0)
        self.assertEqual(self.client.delete(path).status_code, 403)
        self.assertEqual(self.client.put(star).status_code, 403)
        self.scope = AccessScope(username='u')
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.get(path + '/messages').status_code, 404)
        self.assertEqual(self.client.get('chat/sessions/page').json()['total'], 0)
        self.assertEqual(self.client.get('chat/favorites').json()['total'], 0)
        self.assertEqual(self.client.get('chat/sessions').json(), [])

    def test_revoked_answer_not_searchable_or_previewed(self):
        self.seed_session()
        with self.sessions.begin() as db:
            db.add(MessageOrigin(message_id='a', user_id='u', document_ids=['no-longer-available']))
            db.add(Favorite(username='u', message_id='a'))
        self.scope = AccessScope(username='u', kb_ids=[], extra={'tiers': {}, 'permissions': []})
        self.assertEqual(self.client.get('chat/sessions/page?keyword=答案').json()['total'], 0)
        self.assertNotIn('关键字', self.client.get('chat/favorites').text)
        self.assertEqual(self.client.put('chat/sessions/s/favorites/a?enabled=false').status_code, 200)
        self.assertEqual(self.client.put('chat/sessions/s/favorites/a?enabled=true').status_code, 403)

    def test_handoff_does_not_change_satisfaction(self):
        self.seed_session()
        with self.sessions.begin() as db:
            db.add(Feedback(id='old', question='旧', feedback_type='dislike', issue_type='转人工'))
            db.add(Feedback(id='like', question='好', feedback_type='like'))
        result = self.client.post('chat/feedback', json={'question': '你好', 'session_id': 's',
                                  'message_id': 'a', 'feedback_type': 'handoff', 'issue_type': '转人工'})
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(self.client.get('workbench/overview').json()['data']['问答满意度'], 100)
        with self.sessions() as db:
            self.assertEqual(db.get(ChatMessage, 'a').feedback, 'like')
            self.assertEqual(db.get(Feedback, result.json()['id']).feedback_type, 'handoff')

    def stream_setup(self, fail=False):
        chunk = RetrievedChunk(chunk_id='c', document_id='d', document_title='手册', kb_id='kb', content='说明', score=1)
        result = SearchResponse(query='问', mode='hybrid', total=1, chunks=[chunk], took_ms=1)
        model = SimpleNamespace(model='test')

        def generate(messages, *, scene, info):
            info.update(model=model, tokens=13)
            yield '回答'
            if fail:
                raise chat.LLMError('incomplete')
            yield '[1]'

        self.enterContext(patch.object(chat.retriever, 'search', return_value=result))
        self.enterContext(patch.multiple(chat, resolve=lambda _: model, understand=lambda *_: QueryPlan('问', '问'),
                                         llm_available=lambda _: True, stream=generate))

    def test_stream_checks_knowledge_before_sending_first_delta(self):
        self.stream_setup()
        self.scope = AccessScope(username='u', user_id='u', kb_ids=['kb'],
                                 extra={'tiers': {'kb': 1}, 'permissions': ['ask']})
        with patch.object(chat.acl, 'resolve', return_value=self.scope):
            response = self.client.post('chat/completions/stream', json={'question': '问'})
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(len(events), 1)
        self.assertIn('访问范围已变化', events[0]['error'])
        with self.sessions() as db:
            self.assertIsNone(db.scalar(select(ChatSession)))

    def test_model_stream_reports_usage_and_rejects_unfinished_response(self):
        model = ResolvedModel('http://model.test', '', 'test', 5, 0, 100, 'settings')
        lines = ['data: {"choices":[{"delta":{"content":"片段"}}]}',
                 'data: {"usage":{"total_tokens":26},"choices":[]}', 'data: [DONE]']

        def respond(request):
            self.assertTrue(json.loads(request.content)['stream'])
            return httpx.Response(200, text=chr(10).join(lines))

        with (httpx.Client(transport=httpx.MockTransport(respond)) as client,
              patch.object(llm, '_shared_client', return_value=client),
              patch.object(llm, '_candidates', return_value=[model])):
            info = {}
            self.assertEqual(list(llm.stream([], info=info)), ['片段'])
            self.assertEqual(info, {'model': model, 'tokens': 26})
            lines.pop()
            with self.assertRaises(llm.LLMError):
                list(llm.stream([]))

    def test_stream_and_terminal_result(self):
        self.stream_setup()
        response = self.client.post('chat/completions/stream', json={'question': '问'})
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[:-1], [{'delta': '回答'}, {'delta': '[1]'}], events)
        answer = events[-1]['result']
        self.assertEqual((answer['answer'], answer['token'], answer['model']), ('回答[1]', 13, 'test'))
        self.assertEqual(answer['citations'][0]['document_id'], 'd')
        with self.sessions() as db:
            self.assertEqual(db.get(ChatMessage, answer['assistant_message_id']).content, '回答[1]')

    def test_stream_cancel_and_failure_never_commit_partial_answer(self):
        self.stream_setup(fail=True)
        with self.sessions() as db:
            steps = chat.chat_steps(db, ChatRequest(question='问'), self.scope)
            self.assertEqual(next(part for part in steps if part), '回答')
            steps.close()
        response = self.client.post('chat/completions/stream', json={'question': '问'})
        self.assertIn('error', json.loads(response.text.splitlines()[-1]))
        with self.sessions() as db:
            self.assertIsNone(db.scalar(select(ChatSession)))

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

    def test_stream_compatibility_retries_rejected_options_and_captures_usage(self):
        model = ResolvedModel('http://model.test', '', 'test', 5, 0, 100, 'settings')
        requests = []
        def respond(request):
            params = json.loads(request.content)
            requests.append(params)
            if 'stream_options' in params:
                return httpx.Response(422)
            return httpx.Response(200, text='\n'.join([
                'data: {"choices":[{"delta":{"content":"答"}}]}',
                'data: {"usage":{"prompt_tokens":8,"completion_tokens":4},"choices":[]}', 'data: [DONE]']))
        with (httpx.Client(transport=httpx.MockTransport(respond)) as client,
              patch.object(llm, '_shared_client', return_value=client),
              patch.object(llm, '_candidates', return_value=[model])):
            info = {}
            self.assertEqual(list(llm.stream([], info=info)), ['答'])
            self.assertEqual(len(requests), 2)
            self.assertEqual((info['tokens'], info['breakdown']), (12, (8, 4)))
