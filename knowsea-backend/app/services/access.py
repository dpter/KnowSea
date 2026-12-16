"""单企业授权：功能能力与资源范围相交，业务数据库是最终判定依据。"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import AccessScope, scope_for_user
from app.core.config import settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.utils import new_id
from app.db.models import (
    AccessEvent,
    AccessRole,
    DirectoryNode,
    Document,
    DocumentPolicy,
    Feedback,
    KnowledgeBase,
    MemberProfile,
    Membership,
    MessageOrigin,
    ResourceGrant,
    RoleBinding,
    TaskAuthority,
    User,
)

LEVELS = ["公开", "内部", "机密", "绝密"]
TIERS = ("deny", "ask", "read", "edit", "manage", "owner")
CAPABILITIES = {
    "ask": "智能问答",
    "read": "浏览文档及引用",
    "create": "创建知识库",
    "edit": "上传与编辑文档",
    "chunk": "编辑切片",
    "retry": "重试入库",
    "manage": "知识库设置与授权",
    "review": "反馈复核",
    "evaluate": "评测管理",
    "models": "模型配置",
    "directory": "组织与用户管理",
    "audit": "审计查询",
    "connectors": "连接器管理",
    "overview": "全局运营看板",
    "monitor": "全局监控与告警管理",
    "billing": "问答费用统计与定价",
    "vectors": "全局向量库管理与重建",
}
BASIC = ["ask", "read"]
EDITOR = BASIC + ["edit", "chunk", "retry"]
REVIEWER = BASIC + ["review", "evaluate"]
MANAGER = EDITOR + ["manage", "review", "evaluate"]
BUILTIN = {
    "super": ("超级管理员", list(CAPABILITIES)),
    "system": ("系统管理员", BASIC + ["directory", "create"]),
    "model": ("模型管理员", BASIC + ["models"]),
    "manager": ("知识库管理员", MANAGER + ["create"]),
    "editor": ("知识编辑员", EDITOR),
    "reviewer": ("知识复核员", REVIEWER),
    "member": ("普通用户", BASIC),
    "auditor": ("审计员", ["audit"]),
}
MINIMUM = {
    "ask": 1,
    "read": 2,
    "edit": 3,
    "chunk": 3,
    "retry": 3,
    "manage": 4,
    "review": 2,
    "evaluate": 2,
    "connectors": 4,
    "owner": 5,
}


def today():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def event(db, actor, action, target, **detail):
    db.add(AccessEvent(id=new_id("evt"), actor=actor, action=action, target=target, detail=detail))


def bootstrap(db: Session):
    """启动时一次性转换旧账号范围。保留旧列但不再以它们或可见性描述推断新授权。"""
    for key, (name, perms) in BUILTIN.items():
        role = db.get(AccessRole, key)
        if not role:
            db.add(AccessRole(id=key, name=name, builtin=True, permissions=perms))
        elif key == "super" and role.builtin:
            missing = [p for p in ("monitor", "billing", "vectors") if p not in role.permissions]
            if missing:
                role.permissions = [*role.permissions, *missing]
    if not db.get(DirectoryNode, "root"):
        db.add(DirectoryNode(id="root", name="我的企业", code="ROOT", kind="org"))
    db.flush()
    departments = {n.name: n.id for n in db.scalars(select(DirectoryNode).filter_by(kind="org"))}
    known = set(db.scalars(select(KnowledgeBase.id)))
    for user in db.scalars(select(User).where(~User.id.in_(select(MemberProfile.user_id)))):
        if user.department and user.department not in departments:
            ident = new_id("org")
            db.add(DirectoryNode(id=ident, kind="org", name=user.department, code=ident, parent_id="root"))
            departments[user.department] = ident
        key = "user:" + user.id
        db.add(MemberProfile(user_id=user.id))
        db.add(Membership(user_id=user.id, node_id=departments.get(user.department, "root"), main=True))
        db.add(RoleBinding(principal=key, role_id="super" if user.role == "admin" else "member"))
        if user.role == "admin" and not user.security_levels:
            user.security_levels = LEVELS[:2]
        for kb in set(user.kb_ids or []) & known:
            db.add(ResourceGrant(id=new_id("grant"), kb_id=kb, principal=key, tier="read"))
        event(db, "system", "migration", user.id, legacy_role=user.role)
    db.commit()


def resolve(db, user):
    if not user or not user.is_active:
        raise UnauthorizedError("账号不存在或已停用")
    profile = db.get(MemberProfile, user.id)
    if profile is None:
        if db.get(DirectoryNode, "root"):
            raise UnauthorizedError("账号尚未初始化")
        return scope_for_user(user)  # 未迁移的旧库；生产启动在开放接口前完成迁移
    now = today()
    if profile.tenant_id != "default" or (profile.valid_to and profile.valid_to < now):
        raise UnauthorizedError("账号已过期或不属于当前企业")
    nodes = {
        n.id: n
        for n in db.scalars(select(DirectoryNode))
        if n.active and (not n.valid_to or n.valid_to >= now)
    }
    principals = {"all", "user:" + user.id}
    for node_id in db.scalars(select(Membership.node_id).filter_by(user_id=user.id)):
        node = nodes.get(node_id)
        if not node:
            continue
        if node.kind == "group":
            principals.add("group:" + node.id)
            continue
        branch = set()
        while node and node.id not in branch:
            branch.add(node.id)
            if node.id == "root":
                principals.add("org:" + node_id)
                principals.update("tree:" + i for i in branch)
                break
            node = nodes.get(node.parent_id)
    roles = list(
        db.scalars(
            select(AccessRole)
            .join(RoleBinding, AccessRole.id == RoleBinding.role_id)
            .where(RoleBinding.principal.in_(principals))
        ).unique()
    )
    perms = {p for r in roles for p in r.permissions}
    tiers, sources = {}, {}
    for g in db.scalars(select(ResourceGrant).where(ResourceGrant.principal.in_(principals))):
        if g.valid_to and g.valid_to < now:
            continue
        level = TIERS.index(g.tier)
        old = tiers.get(g.kb_id, -1)
        if level == 0 or (old != 0 and level > old):
            tiers[g.kb_id] = level
        sources.setdefault(g.kb_id, []).append(
            {"principal": g.principal, "tier": g.tier, "valid_to": g.valid_to}
        )
    blocked = {
        p.document_id
        for p in db.scalars(
            select(DocumentPolicy)
            .join(Document, Document.id == DocumentPolicy.document_id)
            .where(Document.kb_id.in_(tiers))
        )
        if not principals.intersection(p.principals)
    }
    info = dict(
        revision=profile.revision,
        permissions=sorted(perms),
        principals=principals,
        roles=[r.id for r in roles],
        sources=sources,
        tiers=tiers,
        blocked=blocked,
    )
    scope = AccessScope(
        user_id=user.id,
        username=user.username,
        security_levels=user.security_levels or ["公开"],
        role="super" if "super" in info["roles"] else "user",
        extra=info,
        kb_ids=[k for k, v in tiers.items() if v > 0],
    )
    return scope


def can(scope, action, kb=None):
    if scope.is_admin:
        return True
    if "tiers" not in scope.extra:
        return action in BASIC and (kb is None or scope.kb_ids is None or kb in scope.kb_ids)
    if kb is None:
        return action in scope.extra["permissions"]
    tier = scope.extra["tiers"].get(kb, 0)
    if action == "owner":
        return tier == 5
    return tier >= MINIMUM[action] and (can(scope, action) or (tier == 5 and action in MANAGER))


def require(scope, action, kb=None):
    if not can(scope, action, kb):
        raise ForbiddenError("未获得该操作或资源的授权")


def limited(scope, action="read"):
    if scope.is_admin:
        return scope
    if "tiers" not in scope.extra:
        return scope if action in BASIC else replace(scope, kb_ids=[])
    return replace(scope, kb_ids=[k for k in scope.kb_ids if can(scope, action, k)])


def operational_kbs(scope, ids):
    return [k for k in ids if any(can(scope, a, k) for a in ("edit", "chunk", "manage", "retry"))]


def conditions(scope, action="read"):
    if scope.is_admin:
        return []
    ids = limited(scope, action).kb_ids
    result = [] if ids is None else [Document.kb_id.in_(ids)]
    if scope.security_levels is not None:
        result.append(Document.security_level.in_(scope.security_levels))
    if scope.departments is not None:
        result.append(Document.department.in_(scope.departments))
    if action == "read" and "tiers" in scope.extra:
        # 运营人员可在管理端处理未发布稿，读者只能阅读已发布、有效的文档。
        operators = operational_kbs(scope, ids)
        result.append(or_(Document.kb_id.in_(operators), published_document()))
    if scope.extra.get("blocked"):
        result.append(Document.id.not_in(scope.extra["blocked"]))
    return result


def published_document():
    return (
        Document.kb_id.in_(select(KnowledgeBase.id).where(KnowledgeBase.status == "active").correlate(None))
        & (Document.status == "ready")
        & or_(Document.valid_to.is_(None), Document.valid_to == "", Document.valid_to >= today())
    )


def visibility_labels(db, scope, kb_ids):
    if not kb_ids or "tiers" not in scope.extra:
        return {}
    labels = {k: "私有" for k in kb_ids}
    rows = db.execute(
        select(ResourceGrant.kb_id, ResourceGrant.principal).where(
            ResourceGrant.kb_id.in_(kb_ids),
            ResourceGrant.tier.not_in(["owner", "deny"]),
            or_(ResourceGrant.valid_to.is_(None), ResourceGrant.valid_to >= today()),
        )
    )
    for kb, principal in rows:
        if principal == "all":
            labels[kb] = "企业内部公开"
        elif labels[kb] == "私有":
            labels[kb] = "指定范围"
    return labels


def visible_documents(db, scope, ids, action="ask"):
    if not ids:
        return {}
    return dict(
        db.execute(
            select(Document.id, Document.kb_id)
            .join(KnowledgeBase)
            .where(
                Document.id.in_(ids),
                KnowledgeBase.status == "active",
                Document.status == "ready",
                or_(Document.valid_to.is_(None), Document.valid_to == "", Document.valid_to >= today()),
                *conditions(scope, action),
            )
        ).all()
    )


def origins(db, scope, message_ids, action="ask"):
    """None 表示来源不完整或已撤权；空列表表示已确认本轮没有引用知识。"""
    if not message_ids:
        return {}
    rows = db.scalars(select(MessageOrigin).where(MessageOrigin.message_id.in_(message_ids))).all()
    docs = visible_documents(db, scope, {d for r in rows for d in r.document_ids}, action)
    from app.db.platform_schema import platform_enabled
    current, recorded = {}, {}
    if docs and platform_enabled():
        from app.db.platform import Domain, MessageRevision
        current = dict(db.execute(select(Document.id, Document.active_revision).join(
            Domain, Domain.kb_id == Document.kb_id).where(Document.id.in_(docs))).all())
        recorded = {(m.message_id, m.document_id): m.revision for m in db.scalars(
            select(MessageRevision).where(MessageRevision.message_id.in_(message_ids)))}
    return {r.message_id: r.document_ids for r in rows if all(d in docs and
            (d not in current or recorded.get((r.message_id, d)) == current[d] and current[d])
            for d in r.document_ids)}


def reviewable(db, scope, items):
    if scope.is_admin:
        return items
    allowed = origins(db, scope, [f.message_id for f in items if f.message_id], "review")
    return [
        f
        for f in items
        if f.kb_id
        and can(scope, "review", f.kb_id)
        and (f.message_id in allowed or (not f.message_id and not f.answer and not f.citations))
    ]


def eval_allowed(scope, kb_ids):
    return scope.is_admin or (bool(kb_ids) and all(can(scope, "evaluate", k) for k in kb_ids))


def case_sources(db, scope, case_ids):
    """手工题归属评测集；由反馈转入的题另需通过原消息的文档权限。"""
    sources = {ident: [] for ident in case_ids}
    if not sources or "tiers" not in scope.extra:
        return sources
    rows = db.execute(
        select(Feedback.eval_case_id, Feedback.message_id).where(
            Feedback.eval_case_id.in_(list(sources)), Feedback.message_id.is_not(None)
        )
    ).all()
    visible = origins(db, scope, [message for _, message in rows], "evaluate")
    for ident, message in rows:
        if message not in visible:
            sources.pop(ident, None)
        elif ident in sources:
            sources[ident].extend(visible[message])
    return sources


def bind_task(db, task_id, scope, action):
    if scope and "tiers" in scope.extra:
        db.merge(TaskAuthority(task_id=task_id, user_id=scope.user_id, action=action))


def authorize_task(db, task_id, resource):
    authority = db.get(TaskAuthority, task_id)
    if not authority:
        if db.get(DirectoryNode, "root") and settings.auth_enabled:
            raise ForbiddenError("旧任务没有提交身份，请由有权限的成员重新提交")
        return None
    scope = resolve(db, db.get(User, authority.user_id, populate_existing=True))
    db.refresh(resource)
    require(scope, authority.action, resource.kb_id)
    if resource.security_level not in scope.security_levels or resource.id in scope.extra["blocked"]:
        raise ForbiddenError("任务提交人已无该文档权限")
    if db.scalar(select(KnowledgeBase.status).filter_by(id=resource.kb_id)) != "active":
        raise ForbiddenError("知识库已停用")
    return scope
