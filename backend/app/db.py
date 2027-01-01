"""データベース接続。

DB アクセスは同期（psycopg3 sync）で行う。理由:
  - 重い処理（Import / Export / Validation）はすべて Celery Worker 側にあり、
    HTTP ハンドラが DB で長時間ブロックする設計にしない
  - `COPY FROM STDIN` を含む一括処理は同期 API の方が素直に書ける
  - async ドライバを入れると Alembic・Celery と 2 系統の接続管理が必要になる

外部 HTTP（URL Import / 経路探索 / RT Feed 取得）は httpx の async を使う。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.logging import get_logger
from app.ops.maintenance import operation

logger = get_logger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Engine のシングルトン。最初の利用時に作る。"""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=settings.db_pool_pre_ping,
            # 数百万行の COPY / SELECT を扱うため、暗黙の autocommit は使わない
            future=True,
            echo=False,
        )
        logger.info("database engine created")
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    """トランザクション境界。Service 層と Celery タスクから使う。

    Router から直接使わない（Router → Service → Repository の順を守る / 要件51-7）。
    """
    with operation():
        session = get_session_factory()()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def get_db() -> Iterator[Session]:
    """FastAPI の依存性。**リクエスト = 1 トランザクション**の境界を張る。

    Service は Session を引数で受け取り、自分でセッションを作らない。理由は 2 つ:

      1. 1 リクエスト内で複数の Service を呼んでも 1 トランザクションに収まる。
         Service ごとに `session_scope` を開くと、途中で失敗したときに前半だけ
         コミット済みという状態が生まれる（Trip 複製 + Audit 記録など）。
      2. テストが書ける（要件51-13）。テスト側で Session を差し替えれば、
         実 DB を使いながら各テストをロールバックで独立させられる。

    Celery タスクは HTTP リクエストの外なので `session_scope` を使う。
    """
    with operation():
        session = get_session_factory()()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def check_database() -> None:
    """疎通確認。失敗時は例外を送出する（ヘルスチェックが捕まえる）。"""
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def dispose_engine() -> None:
    """プロセス終了時に接続を閉じる。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
        logger.info("database engine disposed")
    _engine = None
    _session_factory = None
