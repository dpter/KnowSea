"""受控条款抽取，不生成未经证实的数字，不把检索候选当作引用。"""
import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select

from app.core.errors import ForbiddenError
from app.core.injection import detect
from app.db.models import Chunk, Document
from app.db.platform import Domain, MessageRevision, Revision
from app.db.platform_schema import platform_enabled
from app.db.publication import published_chunk
from app.schemas.retrieval import SearchRequest
from app.services import access
from app.services.publications import digest


def controlled(db, ids):
    if not platform_enabled() or ids == []:
        return False
    stmt = select(Domain.code).where(Domain.answer_mode == 'clauses')
    if ids:
        stmt = stmt.where(Domain.kb_id.in_(ids))
    return db.scalar(stmt) is not None


def managed_history(db, ids):
    # 不能把上轮受控来源当成本次检索的已核验证据。
    return bool(platform_enabled() and ids and db.scalar(select(Domain.code).where(Domain.kb_id.in_(ids))))


def query(text, ids, answering=False):
    return SearchRequest(query=text, knowledge_base_ids=ids, top_k=50 if answering else 5,
                         rerank_enabled=False, expand_context=False)


def verified(db, scope, chunk_id, action, kb=None, expected=None):
    row = db.execute(select(Chunk, Revision).join(Document, Document.id == Chunk.document_id).join(
        Revision, Revision.id == Document.active_revision).where(Chunk.id == chunk_id,
        Chunk.kb_id == Document.kb_id, Revision.document_id == Document.id, Revision.status == 'live',
        published_chunk(), access.published_document(), *access.conditions(scope, action))).first()
    if not row:
        raise ForbiddenError()
    c, rev = row
    part = next((p for p in rev.snapshot if p['id'] == chunk_id), None)
    if (kb and c.kb_id != kb or expected and rev.id != expected or digest(rev.snapshot) != rev.fingerprint
            or not part or part['text'] != c.content or not c.content.strip()):
        raise ForbiddenError()
    return rev, part


def bind_message(db, scope, message, docs, chunks):
    if not platform_enabled() or not docs:
        return
    managed = set(db.scalars(select(Document.id).join(Domain, Domain.kb_id == Document.kb_id)
                             .where(Document.id.in_(docs))))
    for ident in managed:
        sources = [c for c in chunks if c.document_id == ident]
        if not sources:
            raise ForbiddenError('来源无法核验，请重新提问')
        for c in sources:
            rev, part = verified(db, scope, c.chunk_id, 'ask')
            if part['text'] != c.content:
                raise ForbiddenError('内容已变更')
        db.add(MessageRevision(message_id=message, document_id=ident, revision=rev.id))


@dataclass
class Finding:
    outcome: str
    text: str
    used: list = field(default_factory=list)
    cited: list = field(default_factory=list)


# 显式声明受支持的字段与量纲；不推断换算、审批动作或历史事实。
FIELDS = {'来料抽检数量': '件', '抽检数量': '件', '住宿上限': '元', '检验费用': '元',
          '复检周期': '天', '检验日期': '日期', '交付日期': '日期', '厚度上限': '毫米'}
METRIC = '|'.join(FIELDS)
SUBJECT = r'[\w\-]{1,40}?'
QUESTION = re.compile(rf'(?P<subject>{SUBJECT})?(?P<metric>{METRIC})(?:是|为)?(?:多少|几件|几天|哪天|什么时候)?[?？]?')
CLAUSE = re.compile(rf'(?P<subject>{SUBJECT})(?P<metric>{METRIC})(?:为|是|:|：)(?P<value>\d{{4}}-\d{{2}}-\d{{2}}|\d+(?:\.\d+)?(?:毫米|件|天|元))')


def extract(db, scope, ids, question, chunks):
    unknown = Finding('insufficient', '现行资料不足以核实该问题，请转人工确认。')
    match = QUESTION.fullmatch(re.sub(r'\s+', '', question))
    if not match or detect(question):
        return unknown
    subject, metric = match.groups()
    if not subject:
        return Finding('clarify', '请补充具体型号或适用对象。')
    # 冲突检测不受 top_k 截断影响，但只在当前员工有权问答的有效资料内进行。
    stmt = select(Chunk).join(Document).where(Document.kb_id.in_(ids), Chunk.kb_id == Document.kb_id,
        published_chunk(), access.published_document(), *access.conditions(scope, 'ask'))
    facts = {}
    for c in db.scalars(stmt):
        if detect(c.content):
            continue
        for line in re.split(r'[。；;\n]', c.content):
            fact = CLAUSE.fullmatch(re.sub(r'\s+', '', line))
            if not fact and re.sub(r'\s+', '', line).startswith(subject + metric):
                return unknown
            if not fact or fact.groups()[:2] != (subject, metric):
                continue
            value = fact['value']
            if FIELDS[metric] == '日期':
                try:
                    date.fromisoformat(value)
                except ValueError:
                    return unknown
            elif not value.endswith(FIELDS[metric]):
                return unknown
            facts.setdefault(value, set()).add(c.id)
    if not facts:
        return unknown
    used = [c for c in chunks if any(c.chunk_id in group for group in facts.values())]
    if len(facts) != 1:
        return Finding('conflict', '现行依据相互冲突，请交由知识负责人复核。', used)
    if not used:
        return unknown
    return Finding('answered', '现行标准为' + next(iter(facts)) + '。', used, used[:1])
