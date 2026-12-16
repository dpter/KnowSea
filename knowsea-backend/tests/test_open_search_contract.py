"""单域开放契约，本地 HTTP 集成复用 response_validators[status]。"""

from pathlib import Path
from unittest import TestCase

import yaml
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate


CONTRACT = Path(__file__).resolve().parents[2] / 'docs' / 'contracts' / 'open-v1.yaml'
PATH = '/open/v1/search'
SCENARIOS = {
    200: {'hit', 'miss'},
    401: {'unauthenticated'},
    403: {'answer_only', 'domain_denied', 'app_disabled'},
    422: {'invalid_request'},
    429: {'quota_exceeded'},
    503: {'unavailable'},
}
ERROR_CODES = {
    401: 'UNAUTHORIZED', 403: 'FORBIDDEN', 422: 'VALIDATION_ERROR',
    429: 'QUOTA_EXCEEDED', 503: 'SERVICE_UNAVAILABLE',
}


class OpenSearchContractTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = yaml.safe_load(CONTRACT.read_text(encoding='utf-8'))
        cls.operation = cls.spec['paths'][PATH]['post']
        cls.request = cls.operation['requestBody']['content']['application/json']
        cls.responses = {
            int(status): response['content']['application/json']
            for status, response in cls.operation['responses'].items()
        }
        # 从整份规范派生校验器，让各层 $ref 仍指向同一份 components。
        root = Draft202012Validator(cls.spec)
        cls.request_validator = root.evolve(schema=cls.request['schema'])
        cls.response_validators = {
            status: root.evolve(schema=body['schema']) for status, body in cls.responses.items()
        }

    def test_openapi_has_four_authenticated_operations(self):
        validate(self.spec)
        self.assertEqual(set(self.spec['paths']), {PATH, '/open/v1/answers', '/open/v1/evidence/{ref}', '/open/v1/feedback'})
        for path, operations in self.spec['paths'].items():
            method = 'get' if 'evidence' in path else 'post'
            self.assertEqual(set(operations), {method})
            self.assertEqual(operations[method]['security'], [{'delegatedIdentity': []}])
        self.assertEqual(set(self.spec['paths'][PATH]), {'post'})
        self.assertEqual(self.operation['security'], [{'delegatedIdentity': []}])
        self.assertTrue(self.operation['requestBody']['required'])
        self.assertEqual(self.operation['parameters'], [{'$ref': '#/components/parameters/Idempotency'}])
        self.assertEqual(set(self.responses), set(SCENARIOS))

    def test_examples_match_their_schemas_and_http_status(self):
        self.assertEqual(set(self.request['examples']), SCENARIOS[200])
        for example in self.request['examples'].values():
            body = example['value']
            self.request_validator.validate(body)
            self.assertEqual(body['domain'], 'travel')
        for status, names in SCENARIOS.items():
            examples = self.responses[status]['examples']
            self.assertEqual(set(examples), names)
            for name, example in examples.items():
                with self.subTest(status=status, name=name):
                    body = example['value']
                    self.response_validators[status].validate(body)
                    if status != 200:
                        self.assertEqual(body['error']['code'], ERROR_CODES[status])
                    for other, validator in self.response_validators.items():
                        if status != other:
                            self.assertFalse(validator.is_valid(body), f'也被 HTTP {other} 接受')

    def test_domain_and_query_boundaries(self):
        good = self.request['examples']['hit']['value']
        self.request_validator.validate({'domain': 'a', 'query': '甲'})
        self.request_validator.validate({'domain': 'a_' + '1' * 30, 'query': '甲' * 512})
        for field, values in {
            'domain': ['', 'a' * 33, 'Travel', '1', 'travel\n', ' travel', ['travel'], None],
            'query': ['', ' \n\t\u3000', '甲' * 513, 5, None],
        }.items():
            self.assertFalse(self.request_validator.is_valid({k: v for k, v in good.items() if k != field}))
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertFalse(self.request_validator.is_valid({**good, field: value}))

    def test_caller_cannot_select_internal_scope_or_search_settings(self):
        body = self.request['examples']['hit']['value']
        for key, value in {
            'knowledge_base_ids': ['kb'], 'document_id': 'doc', 'app_id': 'oa', 'user_id': 'employee',
            'permissions': ['read'], 'filters': {}, 'model': 'custom', 'rerank_enabled': True,
            'threshold': 0.1, 'top_k': 10, 'debug': True, 'as_of': '2026-01-01',
        }.items():
            with self.subTest(key=key):
                self.assertFalse(self.request_validator.is_valid({**body, key: value}))

    def test_hit_miss_and_denial_are_distinct(self):
        ok = self.responses[200]['examples']
        self.assertEqual(ok['miss']['value']['results'], [])
        snippet, = ok['hit']['value']['results']
        self.assertEqual(snippet['version'], 'V2')
        self.assertIn('500元', snippet['snippet'])
        self.assertNotIn('450元', snippet['snippet'])
        denials = self.responses[403]['examples'].values()
        for denial in denials:
            self.assertEqual(denial['value']['error'], {'code': 'FORBIDDEN', 'message': '无检索权限'})
            self.assertNotIn('results', denial['value'])

    def test_only_readable_published_snippets_with_opaque_references(self):
        body = self.responses[200]['examples']['hit']['value']
        validator = self.response_validators[200]
        snippet = body['results'][0]
        # 无页码或章节的文档不能编造定位。
        minimal = {key: snippet[key] for key in ('ref', 'version', 'title', 'snippet')}
        validator.validate(dict(body, results=[minimal]))
        for key in minimal:
            incomplete = {k: v for k, v in minimal.items() if k != key}
            self.assertFalse(validator.is_valid(dict(body, results=[incomplete])))
        for key, value in {
            'page': 0, 'section': ' ', 'ref': '/storage/doc.pdf', 'version': '', 'snippet': '\n',
            'document_id': 'id', 'chunk_id': 'chunk', 'score': 0.9, 'images': [], 'routes': [],
        }.items():
            with self.subTest(key=key):
                self.assertFalse(validator.is_valid(dict(body, results=[{**snippet, key: value}])))
        self.assertFalse(validator.is_valid(dict(body, results=[snippet] * 6)))
        self.assertFalse(validator.is_valid(dict(body, chunks=[])))
        self.assertFalse(validator.is_valid({'results': []}))

    def test_errors_never_include_input_content_or_debug_details(self):
        for status in ERROR_CODES:
            example = next(iter(self.responses[status]['examples'].values()))['value']
            with self.subTest(status=status):
                self.assertEqual(set(example), {'request_id', 'error'})
                self.assertEqual(set(example['error']), {'code', 'message'})
                validator = self.response_validators[status]
                self.assertFalse(validator.is_valid(dict(example, results=[])))
                self.assertFalse(validator.is_valid({'error': example['error']}))
                for extra in ({'details': 'trace'}, {'message': '内部路径 /data/example'}):
                    self.assertFalse(validator.is_valid(dict(example, error={**example['error'], **extra})))
