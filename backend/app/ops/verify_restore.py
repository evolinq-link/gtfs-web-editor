"""Verify an isolated restored DB references only files present in its restored volume."""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import get_settings


def main() -> None:
    database = sys.argv[1]
    if not database.endswith("_restore"):
        raise ValueError("Verification requires an isolated *_restore database")
    settings = get_settings()
    # 復元先は管理ロール（gtfs 等）が所有する。アプリ用の DML ロールでは
    # 新しい *_restore DB に権限が無いため、マイグレーション用 URL を使う。
    base_url = settings.migration_database_url or settings.database_url
    engine = create_engine(make_url(base_url).set(database=database))
    root = Path(settings.file_store_path).resolve()
    with engine.connect() as db:
        paths = db.scalars(
            text("""
            SELECT original_file_path FROM datasets WHERE original_file_path IS NOT NULL
            UNION SELECT file_path FROM exports WHERE file_path IS NOT NULL
        """)
        ).all()
        for relative in paths:
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise RuntimeError(f"Missing restored artifact: {relative}")
    engine.dispose()
    print(f"Verified {len(paths)} restored artifacts")


if __name__ == "__main__":
    main()
