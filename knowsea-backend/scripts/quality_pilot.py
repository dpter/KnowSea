"""可丢弃的本地质检试点。运行后退出即清理；从不复用已有数据库。"""
import argparse
import getpass
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def configure(folder, password):
    os.environ.update(APP_ENV='local', DATABASE_URL='sqlite:///' + (folder / 'quality.db').as_posix(),
        PLATFORM_ENABLED='true', PLATFORM_QUALITY_DEMO='true', PLATFORM_OPEN='true', PLATFORM_ANSWERS='true', AUTH_ENABLED='true',
        AUTH_TOKEN_SECRET=secrets.token_urlsafe(32), BOOTSTRAP_ADMIN_PASSWORD=password,
        API_PREFIX='/api/v1', PARSER_BACKEND='stub', VECTOR_STORE='keyword', RERANK_ENABLED='false',
        LLM_ENABLED='false', QUERY_UNDERSTANDING_ENABLED='false', CONTEXT_ENRICHMENT_ENABLED='false',
        LANGFUSE_ENABLED='false', INGEST_IMAGE_ENRICHMENT='false', MINIO_ENDPOINT='', ALERT_WEBHOOK_URL='',
        INGEST_IMAGE_STORE='false', OPENAI_API_KEY='', LLM_API_KEY='', ALLOWED_UPLOAD_EXTS='.txt',
        UPLOAD_DIR=str(folder / 'uploads'), LOG_FILE_ENABLE='false', LOG_CONSOLE_ENABLE='false',
        RETRIEVAL_MIN_QUALITY='0', CONNECTOR_ALLOWED_ROOTS=str(folder), DEBUG='false')


def prepare(password, check):
    from fastapi.testclient import TestClient
    from app.main import app, initialize_directory
    from app.api.auth import ensure_user
    from app.db.base import init_db, SessionLocal
    from app.services.access import bootstrap

    init_db()
    with SessionLocal() as db:
        initialize_directory(db)
        users = {key: ensure_user(db, key, password, display_name=name, security_levels=['公开', '内部'])
                 for key, name in [('reader', '质检员'), ('asker', '问答员'), ('visitor', '无权访客')]}
        db.flush()
        bootstrap(db)
        members = {name: user.id for name, user in users.items()}
    # 与独立客户端走完全相同的 HTTP 路由；此处不启动后台调度线程。
    client = TestClient(app)

    def call(method, path, body=None, token=None, expected=200, **kw):
        headers = {'Authorization': 'Bearer ' + token} if token else {}
        response = client.request(method, path if path.startswith('/open/') else '/api/v1' + path,
                                  json=body, headers=headers, **kw)
        if response.status_code != expected:
            raise RuntimeError(f'{method} {path} HTTP {response.status_code}；请检查试点配置')
        return response.json()

    def expect(value, step):
        if not value:
            raise RuntimeError(f'不满足预期：{step}')

    def login(name):
        return call('POST', '/auth/login', dict(username=name, password=password))['token']

    admin = login('admin')
    kb = call('POST', '/knowledge-bases', dict(name='来料检验规程', domain='制造业'), admin, 201)['id']
    call('PUT', '/platform/domains', dict(code='quality', kb_id=kb, answer_mode='clauses'), admin)
    for who, tier in [('reader', 'read'), ('asker', 'ask')]:
        call('PUT', '/access/grants/' + kb, dict(principal='user:' + members[who], tier=tier), admin)
    application = dict(code='qms', name='质量工作台', members=list(members.values()), quota=1000)
    call('PUT', '/platform/applications', application, admin)
    call('PUT', '/platform/grants', dict(app='qms', domain='quality',
         operations=['search', 'answers', 'evidence', 'feedback'], valid_to='2099-12-31'), admin)

    def publish(version, previous=None):
        file = ('来料检验规程.txt', (ROOT / 'examples' / f'quality-{version}.txt').read_bytes())
        url = f'/documents/{previous}/versions' if previous else f'/knowledge-bases/{kb}/documents/upload'
        call('POST', url, token=admin, expected=202, files={'file' if previous else 'files': file}, data={'version': version})
        candidate = call('GET', '/platform/revisions', token=admin)[0]
        expect(candidate['version'] == version and candidate['status'] == 'pending', '待审核')
        call('POST', '/platform/revisions/' + candidate['id'], dict(action='approve', reason='虚构示范条款'), admin)
        return candidate

    first = publish('V1')
    if check:
        q = {'domain': 'quality', 'query': 'AX10来料抽检数量是多少？'}
        tokens = {user: login(user) for user in members}
        delegated = {k: call('POST', '/platform/delegations/qms', token=t)['token'] for k, t in tokens.items()}
        token = delegated['reader']

        def dual(fact):
            chat = call('POST', '/chat/completions', dict(question=q['query'], knowledge_base_ids=[kb]), tokens['reader'])
            ext = call('POST', '/open/v1/answers', q, token)
            expect(fact in chat['answer'] and fact in ext['answer'], '双端 ' + fact)
            return ext

        initial = dual('8件')
        ref = initial['citations'][0]['ref']
        call('GET', '/open/v1/evidence/' + ref, token=token)
        call('POST', '/open/v1/feedback', dict(request_id=initial['request_id'], kind='like', event_id='demo'), token)
        for who in ('asker', 'visitor'):
            call('POST', '/open/v1/search', q, delegated[who], 403)
        ask = call('POST', '/open/v1/answers', q, delegated['asker'])
        expect(not ask['citations'] and '8件' in ask['answer'], '仅问答')
        call('POST', '/open/v1/answers', q, delegated['visitor'], 403)
        latest = publish('V2', first['document_id'])
        dual('12件')
        call('GET', '/open/v1/evidence/' + ref, token=token, expected=403)
        call('POST', '/platform/revisions/' + latest['id'], dict(action='withdraw', reason='演练结束'), admin)
        dual('不足')
        call('PUT', '/platform/applications', dict(application, active=False), admin)
        call('POST', '/open/v1/search', q, token, 403)
        print('开发验证通过：三类员工、双端 8件 → 12件 → 无依据、证据失效、反馈、应用停用。')
    client.close()
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='执行离线双端验证，完成后退出')
    args = parser.parse_args()
    password = secrets.token_urlsafe(24) if args.check else getpass.getpass('自定临时演示口令（12–128 位，请勿使用真实密码）：')
    if not 12 <= len(password.strip()) <= 128 or password != password.strip():
        parser.error('需 12–128 位且无首尾空白')
    with TemporaryDirectory(prefix='knowsea-quality-') as tmp:
        configure(Path(tmp), password)
        from app.db.base import engine
        try:
            app = prepare(password, args.check)
            if not args.check:
                import uvicorn
                print('仅本机临时演示，退出后数据清空。管理：admin；质检：reader / asker / visitor。')
                print('启动 Vite 后打开 http://127.0.0.1:5173/quality.html')
                uvicorn.run(app, host='127.0.0.1', port=8000, access_log=False)
        finally:
            engine.dispose()


if __name__ == '__main__':
    main()
