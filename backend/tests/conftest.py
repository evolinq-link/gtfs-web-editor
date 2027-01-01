"""テスト共通の準備。

方針:
  - PostgreSQL / Redis を必要としないテストは常に走る
  - DB を使うテストは、**DB へ到達できない環境では自動 skip** する。
    環境変数で明示させる方式にすると、CI で変数を付け忘れたときに
    「テストが通った」ように見えてしまう
  - DB を使うテストは 1 テスト 1 トランザクションで、必ずロールバックする。
    テーブルの作り直しをしないので速く、テスト間の順序依存も生まれない
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import os
import shutil
import tempfile
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings

# -----------------------------------------------------------------------------
# file-store の隔離
# -----------------------------------------------------------------------------
# 既定の /data/file-store は Docker イメージの中にしか無く、CI の実行環境では
# 作れない（PermissionError）。開発コンテナでも、テストが実際のボリュームへ
# 原本 ZIP や Export を書き込むべきではない。どの Settings よりも先に、
# テストセッション専用の一時ディレクトリへ差し替える（個別に tmp_path を
# 指定するテストは、それぞれの monkeypatch がこれを上書きする）。
_TEST_FILE_STORE = tempfile.mkdtemp(prefix="gtfs-test-file-store-")
os.environ["FILE_STORE_PATH"] = _TEST_FILE_STORE
atexit.register(shutil.rmtree, _TEST_FILE_STORE, ignore_errors=True)
get_settings.cache_clear()

# -----------------------------------------------------------------------------
# DB の到達性
# -----------------------------------------------------------------------------


# **import 時に 1 回だけ確定させる。**
# 後続の fixture が DATABASE_URL を書き換えるため、都度 os.environ から
# 読み直すと「_test」が二重に付いて `gtfs_test_test` を見に行ってしまう。
_BASE_DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://gtfs:gtfs@localhost:5432/gtfs"
)


def _test_database_url() -> str:
    """本番用 DB を壊さないよう、専用の DB 名へ差し替える。"""
    parts = urlsplit(_BASE_DATABASE_URL)
    db_name = parts.path.lstrip("/") or "gtfs"
    if db_name.endswith("_test"):
        # 既にテスト用 DB を指している設定でも二重付与しない
        return _BASE_DATABASE_URL
    return urlunsplit(parts._replace(path=f"/{db_name}_test"))


def _maintenance_url() -> str:
    """CREATE DATABASE を実行するための接続先。"""
    parts = urlsplit(_BASE_DATABASE_URL)
    return urlunsplit(parts._replace(path="/postgres"))


@functools.lru_cache(maxsize=1)
def database_available() -> bool:
    try:
        engine = create_engine(_maintenance_url(), connect_args={"connect_timeout": 2})
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
    except Exception:
        # 到達できない理由は問わない
        return False
    return True


requires_db = pytest.mark.skipif(
    not database_available(),
    reason="PostgreSQL へ到達できないため skip（docker compose up postgres）",
)

# M0 から使っている別名。DB と Redis の両方を必要とするテスト向け。
requires_services = requires_db


# -----------------------------------------------------------------------------
# 設定
# -----------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _test_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """設定キャッシュを毎テストで切る。

    Argon2 のパラメータをテスト用に弱くする。既定（64MiB × 3 回）だと
    1 ハッシュに 100ms 近くかかり、テストが遅くなる。強度の検証は
    test_passwords.py で設定値そのものを見る形で行う。
    """
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOG_FORMAT", "console")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.setenv("ARGON2_TIME_COST", "1")
    monkeypatch.setenv("ARGON2_MEMORY_MIB", "8")
    monkeypatch.setenv("ARGON2_PARALLELISM", "1")
    if database_available():
        monkeypatch.setenv("DATABASE_URL", _test_database_url())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return get_settings()


# -----------------------------------------------------------------------------
# テスト DB
# -----------------------------------------------------------------------------
@pytest.fixture(scope="session")
def _prepared_database() -> Iterator[str]:
    """テスト用 DB を作り、Migration を適用する。セッションで 1 回だけ。"""
    if not database_available():
        pytest.skip("PostgreSQL へ到達できない")

    test_url = _test_database_url()
    db_name = urlsplit(test_url).path.lstrip("/")

    admin_engine = create_engine(_maintenance_url(), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": db_name}
        ).scalar()
        if not exists:
            # 識別子は自前で組み立てるしかない（CREATE DATABASE は
            # パラメータバインドできない）。db_name は DATABASE_URL 由来で
            # 外部入力ではないが、念のため英数字と _ に限定する。
            safe_name = "".join(c for c in db_name if c.isalnum() or c == "_")
            conn.execute(text(f'CREATE DATABASE "{safe_name}"'))
    admin_engine.dispose()

    # Alembic は env.py で get_settings().database_url を読む
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_url
    get_settings.cache_clear()
    try:
        from alembic import command
        from alembic.config import Config

        config = Config("alembic.ini")
        command.upgrade(config, "head")
        yield test_url
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def engine(_prepared_database: str) -> Iterator[Engine]:
    test_engine = create_engine(_prepared_database, poolclass=sa.pool.NullPool)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db_session(engine: Engine) -> Iterator[Session]:
    """1 テスト 1 トランザクション。終了時に必ずロールバックする。

    `join_transaction_mode="create_savepoint"` にしているのが要点である。
    アプリ側（`get_db`）は本番と同じように `commit()` を呼ぶが、それは
    SAVEPOINT の解放になるだけで、外側のトランザクションは開いたまま残る。
    テストのために本番コードの commit を消す必要がない。
    """
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# -----------------------------------------------------------------------------
# アプリと HTTP クライアント
# -----------------------------------------------------------------------------
@pytest.fixture
def app() -> FastAPI:
    """DB を使わないアプリ。CSRF / エラー整形などの検証に使う。"""
    from app.main import create_app

    return create_app()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def db_app(db_session: Session) -> Iterator[FastAPI]:
    """テスト用トランザクションに繋いだアプリ。"""
    from app.db import get_db
    from app.main import create_app

    application = create_app()

    def override_get_db() -> Iterator[Session]:
        # 本番の get_db と同じ振る舞い（成功時 commit）を再現する。
        # savepoint 上で動くため、テスト終了時のロールバックで消える。
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    application.dependency_overrides[get_db] = override_get_db
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
def db_client(db_app: FastAPI) -> Iterator[TestClient]:
    """成功した変更操作のたびに監査ログが増えたかも確かめる（受入条件 AC-19）。"""
    from tests.audit_coverage import AuditCheckingClient

    with AuditCheckingClient(db_app, raise_server_exceptions=False) as test_client:
        yield test_client


# -----------------------------------------------------------------------------
# Redis（レート制限）
# -----------------------------------------------------------------------------
def _clear_rate_limit_keys() -> None:
    # Redis が無くてもテストは成立する（rate_limit は縮退する）ため、
    # 到達できないケースは黙って無視する。
    with contextlib.suppress(Exception):
        from app.security.rate_limit import get_redis, reset_redis_client

        redis_client = get_redis()
        keys = list(redis_client.scan_iter(match="ratelimit:*", count=500))
        if keys:
            redis_client.delete(*keys)
        reset_redis_client()


@pytest.fixture(autouse=True)
def _reset_rate_limits() -> Iterator[None]:
    """テスト間でレート制限カウンタを持ち越さない。

    前のテストのログイン失敗で次のテストがロックされると、実行順に依存した
    不安定なテストになる。

    **前後の両方でクリアする。** 後片付けだけに頼ると、前のテストが異常終了
    したときにカウンタが残り、次のテストが不可解に失敗する。
    """
    _clear_rate_limit_keys()
    yield
    _clear_rate_limit_keys()
