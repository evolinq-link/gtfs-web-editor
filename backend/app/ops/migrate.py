"""起動時マイグレーション。

`docker-entrypoint.sh` から `python -m app.ops.migrate` として、backend / worker /
rt-scheduler の**すべてのコンテナ起動時**に呼ばれる。この3つは互いに
`depends_on` を持たず（`docker-compose.yml`）ほぼ同時に起動しうるため、素朴に
それぞれが `alembic upgrade head` を実行すると、同じスキーマ変更を複数プロセスが
同時に適用しようとして競合しうる。

Postgres の advisory lock で排他制御することで、実際に `alembic upgrade head` を
実行するのは最初に到達した1プロセスだけにし、残りはロック解放後（＝適用完了後）
にすぐ抜ける（`alembic upgrade head` はどのみち冪等なので、2回目の実行は
何もしない）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from sqlalchemy import create_engine, text

from app.config import get_settings
from app.logging import configure_logging, get_logger

logger = get_logger(__name__)

# このアプリ専用の固定ID。Postgres の advisory lock はDB全体でグローバルなので、
# 他のアプリと衝突しないよう適当に大きい値にしている。
MIGRATION_LOCK_KEY = 72_710_042_501


def main() -> int:
    settings = get_settings()
    configure_logging(level=settings.log_level, fmt=settings.log_format)

    # マイグレーションは DDL（将来は CREATE EXTENSION も）を行うため、
    # アプリ実行ロールではなく管理ロールで接続する。未設定なら従来どおり
    # DATABASE_URL を使う（後方互換）。
    migration_url = settings.migration_database_url or settings.database_url
    engine = create_engine(migration_url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            logger.info("waiting for migration lock")
            conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
            try:
                logger.info("running alembic upgrade head")
                alembic_path = shutil.which("alembic")
                if alembic_path is None:
                    logger.error("alembic executable not found on PATH")
                    return 1
                # Alembic は DATABASE_URL を読むため、サブプロセスにだけ
                # マイグレーション用の URL を渡す。引数は固定リテラルのみ。
                env = os.environ.copy()
                env["DATABASE_URL"] = migration_url
                result = subprocess.run(  # noqa: S603
                    [alembic_path, "upgrade", "head"], check=False, env=env
                )
                if result.returncode != 0:
                    logger.error(
                        "alembic upgrade head failed",
                        extra={"extra_fields": {"returncode": result.returncode}},
                    )
                    return result.returncode
                logger.info("migration up to date")
                return 0
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
