"""增量升级旧的演示库；保留所有历史文档和切片。"""
from sqlalchemy import DateTime, Engine, inspect


_ADDITIONS = {
    "documents": {
        "managed_hash": "VARCHAR(64)", "object_uri": "VARCHAR(512)",
        "active_revision": "VARCHAR(64)", "active_job_id": "VARCHAR(64)",
        "file_size": "BIGINT",
        "origin_uri": "VARCHAR(512)", "connector_id": "VARCHAR(64)",
    },
    "feedbacks": {
        "message_id": "VARCHAR(64)", "correction": "TEXT",
        "resolution": "VARCHAR(1000)", "backflow_target": "VARCHAR(32)",
        "eval_case_id": "VARCHAR(64)", "handled_at": "DATETIME",
    },
    "connectors": {"cron": "VARCHAR(128)", "interval_minutes": "INTEGER DEFAULT 0", "next_sync_at": "DATETIME",
                   "scheduled_by": "VARCHAR(64)"},
    "sync_runs": {"trigger_type": "VARCHAR(16) DEFAULT 'manual'", "execution_id": "VARCHAR(64)", "lease_expires_at": "DATETIME"},
    "ingest_jobs": {"execution_id": "VARCHAR(64)", "lease_expires_at": "DATETIME",
                    "stage_history": "JSON", "run_logs": "JSON",
                    "source_type": "VARCHAR(32) DEFAULT 'upload'"},
    "chunks": {
        "ingest_revision": "VARCHAR(64)", "block_order": "INTEGER",
        "block_type": "VARCHAR(20)", "search_text": "TEXT",
        "retrieval_note": "TEXT", "image_refs": "JSON",
        "edited_by": "VARCHAR(64)", "edited_at": "DATETIME", "quality_score": "FLOAT DEFAULT 0",
    },
    "chat_sessions": {"last_turn": "INTEGER DEFAULT 0"},
    "chat_messages": {
        "turn_no": "INTEGER", "kb_id": "VARCHAR(64)",
        "trace": "JSON", "refuse_reason": "VARCHAR(64)",
    },
    "model_instances": {"extra_params": "JSON"},
    "evaluation_runs": {
        "hit_rate": "FLOAT", "answer_relevancy": "FLOAT", "context_precision": "FLOAT",
        "context_recall": "FLOAT", "refusal_accuracy": "FLOAT",
        "case_count": "INTEGER", "duration_ms": "INTEGER", "details": "JSON",
        "requested_by": "VARCHAR(64)", "completed_cases": "INTEGER",
        "error_message": "VARCHAR(255)", "lease_expires_at": "DATETIME",
    },
}


def upgrade_ingest_schema(engine: Engine) -> None:
    with engine.begin() as connection:
        schema = inspect(connection)
        tables = set(schema.get_table_names())
        for table, fields in _ADDITIONS.items():
            if table not in tables:
                continue  # 表还不存在时交给 create_all 处理
            existing = {column["name"] for column in schema.get_columns(table)}
            for name, column_type in fields.items():
                if name not in existing:
                    # 名称和类型仅使用上述常量，不接受外部输入。
                    ddl_type = DateTime().compile(dialect=connection.dialect) if column_type == "DATETIME" else column_type
                    connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}")
        if 'chat_messages' in tables and engine.dialect.name in ('mysql', 'mariadb', 'postgresql'):
            columns = {c['name']: c['type'] for c in schema.get_columns('chat_messages')}
            if 0 < (getattr(columns.get('model'), 'length', 0) or 0) < 128:
                widen = ('ALTER COLUMN model TYPE VARCHAR(128)' if engine.dialect.name == 'postgresql'
                         else 'MODIFY COLUMN model VARCHAR(128) NULL')
                connection.exec_driver_sql('ALTER TABLE chat_messages ' + widen)
        schema = inspect(connection)
        unique_keys = schema.get_unique_constraints("documents") + schema.get_indexes("documents")
        if not any(
            entry["column_names"] == ["kb_id", "managed_hash"] and entry.get("unique", True)
            for entry in unique_keys
        ):
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_documents_managed_hash ON documents (kb_id, managed_hash)"
            )
