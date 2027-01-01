"""同じ利用者の同時ログイン（実 commit・別接続）のテスト。

`users` は版数（`version`）で楽観ロックしている。全員が同じ版の行を読んでから
更新すると、2 件目以降が StaleDataError になりログインに失敗していた。
SAVEPOINT のテストでは接続が 1 本なので再現しない。
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pyotp
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models.user import User, UserSession
from app.security import mfa_challenge
from app.security.passwords import hash_password
from app.services import auth_service, mfa_service
from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, enable_mfa, make_user

pytestmark = requires_db

WRONG_PASSWORD = "wrong-password-1234"


@dataclass
class CommittedUser:
    sessions: sessionmaker[Session]
    user_id: int
    username: str

    def load(self) -> User:
        with self.sessions() as db:
            user = db.get(User, self.user_id)
            assert user is not None
            return user

    def session_count(self) -> int:
        with self.sessions() as db:
            return db.scalar(select(func.count()).where(UserSession.user_id == self.user_id)) or 0

    def login(self, password: str = TEST_PASSWORD, *, ip_address: str = "192.0.2.1") -> str:
        """1 リクエスト分のログイン。戻り値は結果の種類（例外ならクラス名）。"""
        try:
            with self.sessions.begin() as db:
                result = auth_service.login(
                    db,
                    username=self.username,
                    password=password,
                    ip_address=ip_address,
                    user_agent=None,
                )
        except Exception as exc:
            return type(exc).__name__
        return type(result).__name__


@pytest.fixture
def committed_user(_prepared_database: str) -> Iterator[CommittedUser]:
    # 別接続から見えるよう実際に commit する。専用 DB を強制し、finally で消す。
    assert (make_url(_prepared_database).database or "").endswith("_test")
    engine = create_engine(
        _prepared_database,
        pool_size=10,
        connect_args={"options": "-c lock_timeout=5000 -c statement_timeout=10000"},
    )
    # autoflush / expire_on_commit は本番の `app.db.get_session_factory` に合わせる
    sessions = sessionmaker(engine, expire_on_commit=False, autoflush=False)
    username = f"concurrent-{uuid4().hex[:12]}"
    with sessions.begin() as db:
        user_id = make_user(db, username=username).id
    try:
        yield CommittedUser(sessions, user_id, username)
    finally:
        with sessions.begin() as db:
            user = db.get(User, user_id)
            if user is not None:
                db.delete(user)
        engine.dispose()


def _run_together(calls: list[Callable[[], str]]) -> Counter[str]:
    results: list[str] = []
    threads = [
        threading.Thread(target=lambda call=call: results.append(call()), daemon=True)
        for call in calls
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not any(thread.is_alive() for thread in threads)
    return Counter(results)


def _wait_after_password_check(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """全員が利用者行を読み、照合を終えるまで、誰も更新へ進ませない。

    照合が 2 度行われる場合があるので、待つのはスレッドごとに最初の 1 回だけ。
    """
    barrier = threading.Barrier(parties)
    waited = threading.local()
    original = auth_service.verify_password

    def synchronized(password_hash: str, password: str) -> bool:
        matched = original(password_hash, password)
        if not getattr(waited, "done", False):
            waited.done = True
            barrier.wait(timeout=10)
        return matched

    monkeypatch.setattr(auth_service, "verify_password", synchronized)


def test_simultaneous_logins_all_succeed(
    committed_user: CommittedUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 直前に失敗があり、全員が失敗回数を 0 に戻そうとする状況も兼ねる。
    # 別の IP にして、下の 5 件とレート制限の枠を分ける。
    failed = committed_user.login(WRONG_PASSWORD, ip_address="192.0.2.2")
    assert failed == "InvalidCredentialsError"
    _wait_after_password_check(monkeypatch, 5)

    results = _run_together([committed_user.login] * 5)

    assert results == {"LoginResult": 5}
    assert committed_user.session_count() == 5
    user = committed_user.load()
    assert user.failed_login_count == 0
    assert user.last_login_at is not None


def test_simultaneous_failures_are_all_counted(
    committed_user: CommittedUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """数え漏れると、同時に試すことでアカウントロックを避けられてしまう。"""
    attempts = get_settings().login_max_attempts - 1
    _wait_after_password_check(monkeypatch, attempts)

    results = _run_together([lambda: committed_user.login(WRONG_PASSWORD)] * attempts)

    assert results == {"InvalidCredentialsError": attempts}
    user = committed_user.load()
    assert user.failed_login_count == attempts
    assert user.locked_until is None


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("lock", "AccountLockedError"),
        ("deactivate", "AccountInactiveError"),
        ("change_password", "InvalidCredentialsError"),
    ],
)
def test_change_committed_during_password_check_is_respected(
    committed_user: CommittedUser,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    expected: str,
) -> None:
    """照合中に確定したロック・無効化・パスワード変更を、古い値で上書きしない。"""
    original = auth_service.verify_password
    changed = False

    def change_after_check(password_hash: str, password: str) -> bool:
        nonlocal changed
        matched = original(password_hash, password)
        if not changed:
            changed = True
            with committed_user.sessions.begin() as db:
                user = db.get(User, committed_user.user_id)
                assert user is not None
                if change == "lock":
                    user.locked_until = datetime.now(UTC) + timedelta(minutes=15)
                elif change == "deactivate":
                    user.is_active = False
                else:
                    user.password_hash = hash_password("another-password-1234")
        return matched

    monkeypatch.setattr(auth_service, "verify_password", change_after_check)

    assert committed_user.login() == expected
    assert committed_user.session_count() == 0
    if change == "lock":
        assert committed_user.load().locked_until is not None


def test_simultaneous_mfa_logins_all_succeed(
    committed_user: CommittedUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2 段目も同じ行を更新する。TOTP は使い回せないので今と次のコードを使う。"""
    with committed_user.sessions.begin() as db:
        user = db.get(User, committed_user.user_id)
        assert user is not None
        secret = enable_mfa(db, user)

    barrier = threading.Barrier(2)
    original = mfa_service.verify_login

    def synchronized(session: Session, **kwargs: object) -> User:
        user = original(session, **kwargs)  # type: ignore[arg-type]
        barrier.wait(timeout=10)
        return user

    monkeypatch.setattr(mfa_service, "verify_login", synchronized)

    def complete(code: str) -> str:
        challenge = mfa_challenge.create_challenge(committed_user.user_id)
        try:
            with committed_user.sessions.begin() as db:
                result = auth_service.complete_mfa_login(
                    db,
                    challenge_token=challenge,
                    code=code,
                    ip_address="192.0.2.1",
                    user_agent=None,
                )
        except Exception as exc:
            return type(exc).__name__
        return type(result).__name__

    now = datetime.now(UTC)
    codes = [pyotp.TOTP(secret).at(now), pyotp.TOTP(secret).at(now + timedelta(seconds=30))]
    results = _run_together([lambda code=code: complete(code) for code in codes])

    assert results == {"LoginResult": 2}
    assert committed_user.session_count() == 2
