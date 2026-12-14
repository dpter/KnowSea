"""组织、角色、知识授权和审计。只返回管理所需的身份字段。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import current_scope, permission
from app.core.auth import hash_password
from app.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.utils import new_id
from app.db.base import get_db
from app.db.models import (
    AccessEvent,
    AccessRole,
    DirectoryNode,
    Document,
    DocumentPolicy,
    KnowledgeBase,
    MemberProfile,
    Membership,
    ResourceGrant,
    RoleBinding,
    User,
)
from app.services.access import (
    CAPABILITIES,
    LEVELS,
    MINIMUM,
    can,
    event,
    require,
    resolve,
    today,
)

router = APIRouter(prefix="/access", tags=["组织与授权"])


def root(scope):
    return scope.is_admin or "super" in scope.extra.get("roles", [])


def check(ok, message):
    if not ok:
        raise BadRequestError(message)


def get(db, model, ident):
    row = db.get(model, ident)
    if not row:
        raise NotFoundError(model.__tablename__, ident)
    return row


def save(db, scope, action, target, **detail):
    event(db, scope.user_id, action, target, **detail)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("账号、编码、名称或授权对象重复") from exc
    return {"id": target}


def validate_principal(db, key):
    if key == "all":
        return
    kind, _, ident = key.partition(":")
    if kind == "user":
        get(db, User, ident)
    else:
        check(
            kind in ("org", "tree", "group")
            and get(db, DirectoryNode, ident).kind == ("group" if kind == "group" else "org"),
            "无效授权对象",
        )


def manage(scope, kb_id):
    if not root(scope):
        require(scope, "manage", kb_id)


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NodeInput(Form):
    id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["org", "group"]
    code: str = Field(min_length=1, max_length=64)
    parent_id: str | None = None
    manager_id: str | None = None
    valid_to: date | None = None
    active: bool = True
    members: list[str] = []
    roles: list[str] = []


class UserInput(Form):
    id: str | None = None
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    main: str
    secondary: list[str] = []
    groups: list[str] = []
    roles: list[str] = ["member"]
    level: Literal["公开", "内部", "机密", "绝密"] = "内部"
    active: bool = True
    valid_to: date | None = None
    employee_no: str | None = Field(None, max_length=64)
    position: str | None = Field(None, max_length=80)
    email: str | None = Field(None, max_length=160)


class RoleInput(Form):
    id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    permissions: list[str]


class GrantInput(Form):
    principal: str = Field(max_length=90)
    tier: Literal["deny", "ask", "read", "edit", "manage", "owner"]
    valid_to: date | None = None


class PolicyInput(Form):
    principals: list[str] | None = None
    security_level: Literal["公开", "内部", "机密", "绝密"] | None = None


def bindings(db, key, roles, scope):
    previous = set(db.scalars(select(RoleBinding.role_id).filter_by(principal=key)))
    if not root(scope) and (previous | set(roles)) - {"member", "editor", "reviewer", "manager"}:
        raise ForbiddenError("只有超级管理员可分配或修改特权角色")
    for rid in set(roles):
        get(db, AccessRole, rid)
    check("super" not in roles or key.startswith("user:"), "超级管理员只能直接授予个人")
    db.execute(delete(RoleBinding).filter_by(principal=key))
    db.add_all(RoleBinding(principal=key, role_id=rid) for rid in set(roles))


@router.get("/catalog")
def catalog(db=Depends(get_db), scope=Depends(current_scope)):
    admin = can(scope, "directory")
    manager = root(scope) or any(can(scope, "manage", k) for k in scope.kb_ids or [])
    if not (admin or manager):
        raise ForbiddenError()
    roles, members, profiles = {}, {}, {}
    if admin:
        for r in db.scalars(select(RoleBinding)):
            roles.setdefault(r.principal, []).append(r.role_id)
        for m in db.scalars(select(Membership)):
            members.setdefault(m.user_id, []).append(m)
        profiles = {p.user_id: p for p in db.scalars(select(MemberProfile))}
    users = []
    for u in db.scalars(select(User).order_by(User.username)):
        item = dict(id=u.id, username=u.username, display_name=u.display_name, active=u.is_active)
        if admin:
            p = profiles.get(u.id)
            ms = members.get(u.id, [])
            item.update(
                main=next((m.node_id for m in ms if m.main), "root"),
                nodes=[m.node_id for m in ms if not m.main],
                roles=roles.get("user:" + u.id, []),
                level=next((v for v in reversed(LEVELS) if v in (u.security_levels or [])), "公开"),
                **{k: getattr(p, k, None) for k in ("employee_no", "position", "email", "valid_to")},
            )
        users.append(item)
    nodes = []
    for n in db.scalars(select(DirectoryNode).order_by(DirectoryNode.name)):
        item = dict(id=n.id, name=n.name, kind=n.kind, parent_id=n.parent_id, active=n.active)
        if admin:
            item.update(
                code=n.code,
                manager_id=n.manager_id,
                valid_to=n.valid_to,
                roles=roles.get("group:" + n.id, []),
            )
        nodes.append(item)
    kbs = [
        dict(id=k.id, name=k.name)
        for k in db.scalars(select(KnowledgeBase))
        if root(scope) or can(scope, "manage", k.id)
    ]
    return dict(
        users=users,
        nodes=nodes,
        kbs=kbs,
        levels=LEVELS,
        permissions=CAPABILITIES,
        roles=list(db.scalars(select(AccessRole))) if admin else [],
    )


@router.post("/nodes")
def node(body: NodeInput, db=Depends(get_db), scope=Depends(permission("directory"))):
    n = get(db, DirectoryNode, body.id) if body.id else DirectoryNode(id=new_id(body.kind), kind=body.kind)
    check(n.kind == body.kind, "不能变更组织类型")
    if n.id == "root":
        check(body.active and not body.valid_to and not body.parent_id, "根组织不能停用、到期或移动")
    elif n.kind == "org":
        parent, seen = body.parent_id or "root", {n.id}
        n.parent_id = parent
        while parent:
            entry = get(db, DirectoryNode, parent)
            check(entry.kind == "org" and parent not in seen, "上级部门无效或形成循环")
            seen.add(parent)
            parent = entry.parent_id
    else:
        for uid in set(body.members):
            get(db, User, uid)
        bindings(db, "group:" + n.id, body.roles, scope)
        db.execute(delete(Membership).filter_by(node_id=n.id))
        db.add_all(Membership(user_id=uid, node_id=n.id) for uid in set(body.members))
    if body.manager_id:
        get(db, User, body.manager_id)
    n.name, n.code, n.active, n.manager_id = body.name, body.code, body.active, body.manager_id
    n.valid_to = body.valid_to and body.valid_to.isoformat()
    db.add(n)
    return save(db, scope, "node.save", n.id, **body.model_dump(mode="json", exclude={"id"}))


@router.post("/users")
def user(body: UserInput, db=Depends(get_db), scope=Depends(permission("directory"))):
    u = get(db, User, body.id) if body.id else User(id=new_id("usr"), username=body.username, role="user")
    check(body.username == u.username, "登录名不可变更")
    check(body.id or body.password, "新用户必须设置初始密码")
    p = get(db, MemberProfile, u.id) if body.id else MemberProfile(user_id=u.id, revision=1)
    if u.id == scope.user_id:
        check(
            body.active and not body.valid_to and (not root(scope) or "super" in body.roles),
            "不能停用自己或移除自己的超级管理员角色",
        )
    if not body.active or body.valid_to:
        check(
            not db.scalar(select(ResourceGrant.id).filter_by(principal="user:" + u.id, tier="owner")),
            "请先移交知识库负责人",
        )
    main = get(db, DirectoryNode, body.main)
    for key in {body.main, *body.secondary}:
        check(get(db, DirectoryNode, key).kind == "org", "所属部门无效")
    for key in set(body.groups):
        check(get(db, DirectoryNode, key).kind == "group", "用户组无效")
    if not root(scope):
        existing = set(db.scalars(select(Membership.node_id).filter_by(user_id=u.id)))
        affected = {"group:" + k for k in existing.union(body.groups)}
        if db.scalar(
            select(RoleBinding.role_id).where(
                RoleBinding.principal.in_(affected),
                RoleBinding.role_id.not_in(["member", "editor", "reviewer", "manager"]),
            )
        ):
            raise ForbiddenError("只有超级管理员可维护特权组成员账号")
        check(
            LEVELS.index(body.level) <= 1 and not set(u.security_levels or []) - set(LEVELS[:2]),
            "高密级账号由超级管理员维护",
        )
    bindings(db, "user:" + u.id, body.roles, scope)
    db.execute(delete(Membership).filter_by(user_id=u.id))
    db.add_all(
        Membership(user_id=u.id, node_id=i, main=i == body.main)
        for i in {body.main, *body.secondary, *body.groups}
    )
    if body.password:
        u.password_hash = hash_password(body.password)
    if body.id and (body.password or not body.active):
        p.revision += 1
    u.display_name, u.is_active, u.department = body.display_name, body.active, main.name[:64]
    u.security_levels = LEVELS[: LEVELS.index(body.level) + 1]
    p.valid_to = body.valid_to and body.valid_to.isoformat()
    p.employee_no, p.position, p.email = body.employee_no, body.position, body.email
    db.add_all([u, p])
    return save(
        db,
        scope,
        "user.save",
        u.id,
        roles=body.roles,
        main=body.main,
        secondary=body.secondary,
        groups=body.groups,
        active=body.active,
        level=body.level,
        password_reset=bool(body.password),
    )


@router.post("/roles")
def role(body: RoleInput, db=Depends(get_db), scope=Depends(current_scope)):
    if not root(scope):
        raise ForbiddenError()
    r = get(db, AccessRole, body.id) if body.id else AccessRole(id=new_id("role"))
    check(not r.builtin and set(body.permissions) <= CAPABILITIES.keys(), "内置角色不可修改或权限点无效")
    r.name, r.permissions = body.name, sorted(set(body.permissions))
    db.add(r)
    return save(db, scope, "role.save", r.id, name=r.name, permissions=r.permissions)


@router.get("/grants/{kb_id}")
def grants(kb_id: str, db=Depends(get_db), scope=Depends(current_scope)):
    manage(scope, kb_id)
    return list(db.scalars(select(ResourceGrant).filter_by(kb_id=kb_id)))


@router.put("/grants/{kb_id}")
def grant(kb_id: str, body: GrantInput, db=Depends(get_db), scope=Depends(current_scope)):
    manage(scope, kb_id)
    kb = db.scalar(select(KnowledgeBase).filter_by(id=kb_id).with_for_update())
    check(kb, "知识库不存在")
    validate_principal(db, body.principal)
    g = db.scalar(select(ResourceGrant).filter_by(kb_id=kb_id, principal=body.principal))
    old = g.tier if g else None
    if old == "owner":
        raise ConflictError("请先把负责人移交给其他用户")
    if body.tier == "owner":
        if not root(scope):
            require(scope, "owner", kb_id)
        check(body.principal.startswith("user:") and not body.valid_to, "负责人只能是长期有效用户")
        uid = body.principal[5:]
        u = get(db, User, uid)
        check(u.is_active and not get(db, MemberProfile, uid).valid_to, "请选择长期有效用户")
        previous = db.scalar(select(ResourceGrant).filter_by(kb_id=kb_id, tier="owner"))
        if previous:
            db.delete(previous)
        kb.owner = u.username
    if not g:
        g = ResourceGrant(id=new_id("grant"), kb_id=kb_id, principal=body.principal)
        db.add(g)
    g.tier, g.valid_to = body.tier, body.valid_to and body.valid_to.isoformat()
    save(db, scope, "grant.save", kb_id, before=old, **body.model_dump(mode="json"))
    return {"id": g.id}


@router.delete("/grants/{grant_id}")
def revoke(grant_id: str, db=Depends(get_db), scope=Depends(current_scope)):
    g = get(db, ResourceGrant, grant_id)
    manage(scope, g.kb_id)
    check(g.tier != "owner", "请先移交负责人")
    db.delete(g)
    return save(db, scope, "grant.revoke", g.kb_id, principal=g.principal, before=g.tier)


def policy_document(db, scope, ident):
    d = get(db, Document, ident)
    require(scope, "manage", d.kb_id)
    if not scope.is_admin and (
        d.security_level not in scope.security_levels or ident in scope.extra.get("blocked", set())
    ):
        raise ForbiddenError()
    return d


@router.get("/documents/{ident}")
def policy(ident: str, db=Depends(get_db), scope=Depends(current_scope)):
    d = policy_document(db, scope, ident)
    rule = db.get(DocumentPolicy, ident)
    return dict(principals=rule.principals if rule else None, security_level=d.security_level)


@router.put("/documents/{ident}")
def set_policy(ident: str, body: PolicyInput, db=Depends(get_db), scope=Depends(current_scope)):
    d = policy_document(db, scope, ident)
    check(d.source_type != "connector", "连接器文档应按来源统一管理，暂不支持逐版本设置权限")
    rule = db.get(DocumentPolicy, ident)
    previous = dict(principals=rule.principals if rule else None, security_level=d.security_level)
    if body.security_level:
        check(scope.is_admin or body.security_level in scope.security_levels, "不能超出本人密级")
        d.security_level = body.security_level
    if "principals" not in body.model_fields_set:
        # 单独调整密级时保留原名单；仅显式提交 null 才恢复继承。
        pass
    elif body.principals is None:
        if rule:
            db.delete(rule)
    else:
        for key in body.principals:
            validate_principal(db, key)
        check(
            scope.is_admin or scope.extra["principals"].intersection(body.principals), "请保留自己的访问权限"
        )
        db.merge(DocumentPolicy(document_id=ident, principals=sorted(set(body.principals))))
    return save(
        db, scope, "document.policy", ident, before=previous, after=body.model_dump(exclude_unset=True)
    )


@router.get("/explain")
def explain(
    user_id: str, kb_id: str, document_id: str | None = None, db=Depends(get_db), scope=Depends(current_scope)
):
    manage(scope, kb_id)
    target_user = get(db, User, user_id)
    from app.core.errors import UnauthorizedError

    try:
        target = resolve(db, target_user)
    except UnauthorizedError:
        return dict(allowed=False, reasons=["账号已停用或过期"], sources=[], actions=[])
    kb = get(db, KnowledgeBase, kb_id)
    reasons = []
    if kb.status != "active":
        reasons.append("知识库未启用")
    if not can(target, "ask", kb_id):
        reasons.append("缺少问答能力或知识库授权，或存在显式拒绝")
    if document_id:
        doc = get(db, Document, document_id)
        check(doc.kb_id == kb_id, "文档不属于该库")
        if doc.security_level not in (target.security_levels or LEVELS):
            reasons.append("密级不足")
        if doc.id in target.extra.get("blocked", set()):
            reasons.append("未在文档授权名单内")
        if doc.status != "ready" or (doc.valid_to and doc.valid_to < today()):
            reasons.append("文档未发布或已过期")
    return dict(
        allowed=not reasons,
        reasons=reasons,
        sources=target.extra.get("sources", {}).get(kb_id, []),
        actions=[a for a in MINIMUM if can(target, a, kb_id)],
    )


@router.get("/events")
def events(
    action: str = "", page: int = Query(1, ge=1), db=Depends(get_db), scope=Depends(permission("audit"))
):
    query = db.query(AccessEvent)
    if action:
        query = query.filter(AccessEvent.action.startswith(action, autoescape=True))
    return dict(
        total=query.count(),
        items=query.order_by(AccessEvent.created_at.desc(), AccessEvent.id.desc())
        .offset((page - 1) * 30)
        .limit(30)
        .all(),
    )
