"""增量升级旧的演示库；保留所有历史文档和切片。"""
from sqlalchemy import Engine, inspect


_ADDITIONS = {
    "documents": {
        "managed_hash": "VARCHAR(64)", "object_uri": "VARCHAR(512)",
        "active_revision": "VARCHAR(64)", "active_job_id": "VARCHAR(64)",
    },
    "ingest_jobs": {"stage_history": "JSON", "run_logs": "JSON"},
    "chunks": {
        "ingest_revision": "VARCHAR(64)", "block_order": "INTEGER",
        "block_type": "VARCHAR(20)", "search_text": "TEXT",
    },
}


def upgrade_ingest_schema(engine: Engine) -> None:
    with engine.begin() as connection:
        for table, fields in _ADDITIONS.items():
            existing = {column["name"] for column in inspect(connection).get_columns(table)}
            for name, column_type in fields.items():
                if name not in existing:
                    # 名称和类型仅使用上述常量，不接受外部输入。
                    connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")
        schema = inspect(connection)
        unique_keys = schema.get_unique_constraints("documents") + schema.get_indexes("documents")
        if not any(
            entry["column_names"] == ["kb_id", "managed_hash"] and entry.get("unique", True)
            for entry in unique_keys
        ):
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_documents_managed_hash ON documents (kb_id, managed_hash)"
            )
