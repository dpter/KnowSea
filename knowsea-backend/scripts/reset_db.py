"""重置 MySQL 演示数据库：删表重建 + 灌种子数据（不删数据库本身）。

运行： python scripts/reset_db.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import Base, SessionLocal, engine, ensure_database  # noqa: E402
from app.db.seed import seed_all  # noqa: E402


def main() -> None:
    ensure_database()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed_all(db)
    print("MySQL 数据库已重置并写入演示数据。")


if __name__ == "__main__":
    main()
