"""只记录回答生成的真实 usage，不从字数反推，也不追溯套用新价格。"""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import case, func, select

from app.db.models import AnswerUsage, ChatMessage, ChatSession, DirectoryNode, Membership, TokenRate


def parse_usage(raw):
    if not isinstance(raw, dict):
        return 0, None, None

    def count(name):
        n = raw.get(name)
        return n if type(n) is int and 0 <= n <= 2_147_483_647 else None

    total, inp, out = map(count, ('total_tokens', 'prompt_tokens', 'completion_tokens'))
    if inp is not None and out is not None and inp + out <= 2_147_483_647:
        if total is None or total == inp + out:
            return inp + out, inp, out
    return total or 0, None, None


def record_answer(db, message_id, actor, model, total, breakdown):
    if not model or model in ('none', 'fallback-echo'):
        return
    department = None
    if actor and actor.user_id:
        department = db.scalar(select(DirectoryNode.name).join(Membership, Membership.node_id == DirectoryNode.id)
                               .where(Membership.user_id == actor.user_id, Membership.main.is_(True),
                                      DirectoryNode.kind == 'org'))
    inp, out = breakdown
    row = AnswerUsage(message_id=message_id, department=department, input_tokens=inp, output_tokens=out)
    rate = db.get(TokenRate, model)
    if rate and rate.model == model and total > 0:
        row.input_price, row.output_price = rate.input_price, rate.output_price
        if inp is not None and out is not None and inp + out == total:
            row.cost = (inp * rate.input_price + out * rate.output_price) / Decimal(1000000)
        elif rate.input_price == rate.output_price:
            row.cost = total * rate.input_price / Decimal(1000000)
    db.add(row)


def usage_query(start, end):
    return select(func.count(ChatMessage.id), func.coalesce(func.sum(ChatMessage.token), 0),
                  func.count(AnswerUsage.cost), func.sum(AnswerUsage.cost)).select_from(ChatMessage).join(
        ChatSession, ChatSession.id == ChatMessage.session_id).outerjoin(
        AnswerUsage, AnswerUsage.message_id == ChatMessage.id).where(
        ChatMessage.role == 'assistant', ChatMessage.created_at >= start, ChatMessage.created_at < end,
        ChatMessage.model.not_in(['', 'none', 'fallback-echo']))


def totals(row):
    n, tokens, priced, amount = row
    return dict(calls=n, tokens=int(tokens), unpriced=n - priced,
                cost=float(amount) if amount is not None else None)


def report(db, start, end):
    stmt = usage_query(start, end)
    def groups(field):
        rows = db.execute(stmt.add_columns(field).group_by(field).order_by(func.sum(ChatMessage.token).desc()))
        return [dict(name=r[-1] or '未记录', **totals(r[:4])) for r in rows]

    # 使用 UTC 边界而不是依赖 SQL 方言/会话时区的日期转换。最多 31 个桶，一次分组。
    days = (end - start).days
    bucket = case(*[(ChatMessage.created_at < start + timedelta(days=i + 1), i)
                    for i in range(days)]).label('day_number')
    daily = {row[-1]: totals(row[:4]) for row in db.execute(stmt.add_columns(bucket).group_by('day_number'))}
    trend = [dict(name=(start + timedelta(days=i, hours=8)).date().isoformat(),
                  **daily.get(i, dict(calls=0, tokens=0, unpriced=0, cost=None))) for i in range(days)]
    return dict(summary=totals(db.execute(stmt).one()), models=groups(ChatMessage.model),
                users=groups(ChatSession.user), departments=groups(AnswerUsage.department), trend=trend)
