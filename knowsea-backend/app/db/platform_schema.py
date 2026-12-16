"""知识平台的增量迁移及写入边界。旧业务表不在这里做重建或回填。"""
from sqlalchemy import UniqueConstraint, inspect, select

from app.core.config import settings
from app.db.base import Base
from app.db.platform import Domain, TABLES


def platform_enabled():
    return (settings.platform_enabled and settings.auth_enabled
            and settings.db_dialect in ('sqlite', 'mysql', 'postgresql')
            and settings.vector_store in ('keyword', 'milvus'))


def _validate(schema, table, *, legacy=False):
    columns = {c['name'] for c in schema.get_columns(table.name)}
    missing = set(table.columns.keys()) - columns
    if missing and not (legacy and table is Domain.__table__ and missing == {'answer_mode'}):
        raise RuntimeError(f'平台表 {table.name} 缺少预期字段，请核对备份和版本')
    uniques = {tuple(item['column_names']) for item in schema.get_unique_constraints(table.name)}
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint) and tuple(constraint.columns.keys()) not in uniques:
            raise RuntimeError(f'平台表唯一约束异常：{table.name}')
    if schema.get_pk_constraint(table.name)['constrained_columns'] != list(table.primary_key.columns.keys()):
        raise RuntimeError(f'平台表主键异常：{table.name}')
    return missing


def preflight(engine):
    """MySQL 的 DDL 隐式提交，先检查所有同名表，再执行增量建表。"""
    with engine.connect() as conn:
        schema = inspect(conn)
        if not platform_enabled():
            if schema.has_table(Domain.__tablename__) and conn.scalar(select(Domain.code).limit(1)) is not None:
                raise RuntimeError('已有受控知识域，不能关闭平台或鉴权；暂停对外服务请关闭 PLATFORM_OPEN')
            return
        for table in TABLES:
            if schema.has_table(table.name):
                _validate(schema, table, legacy=True)


def upgrade_platform(engine):
    with engine.begin() as conn:
        if conn.dialect.name == 'sqlite':
            conn.exec_driver_sql('BEGIN IMMEDIATE')
        schema = inspect(conn)
        migrate_modes = False
        for table in TABLES:
            if schema.has_table(table.name) and _validate(schema, table, legacy=True):
                migrate_modes = True
        # 原试点库的受控条款语义不能因升级变为通用问答。新建域显式写入模式。
        if migrate_modes:
            conn.exec_driver_sql("ALTER TABLE knowledge_domains ADD COLUMN answer_mode VARCHAR(16) NOT NULL DEFAULT 'clauses'")
        Base.metadata.create_all(conn, tables=TABLES)
        schema = inspect(conn)
        for table in TABLES:
            _validate(schema, table)
        if conn.scalar(select(Domain.code).where(Domain.answer_mode.not_in(('rag', 'clauses'))).limit(1)):
            raise RuntimeError('未知的知识域问答模式，请检查平台数据')


def begin_write(db):
    """只在请求的写阶段入口使用，丢弃认证阶段的只读快照。"""
    if db.new or db.dirty or db.deleted:
        raise RuntimeError('不能丢弃未提交的业务变更')
    db.rollback()
    if db.get_bind().dialect.name == 'sqlite':
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    else:
        # 配合业务行锁，等待锁后不能再读取 MySQL 默认的旧快照。
        db.connection(execution_options={'isolation_level': 'READ COMMITTED'})


def lock_domain(db, kb_id):
    return db.scalar(select(Domain).where(Domain.kb_id == kb_id).with_for_update()
                     .execution_options(populate_existing=True))
