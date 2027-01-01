"""初期 admin 作成 CLI（`app.seed.create_admin`）のテスト。

新規環境の最初の管理者はこの CLI でしか作れない。CHECK 制約
`system_admin_role_consistency`（role='admin' ⇒ is_system_admin）が後から
追加された際にこの CLI だけ追従しておらず、新規環境で必ず失敗していた。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import User
from app.seed import create_admin
from tests.conftest import requires_db
from tests.factories import make_user

pytestmark = requires_db

PASSWORD = "create-admin-test-password-1234"


@pytest.fixture(autouse=True)
def _use_test_session(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.contextmanager
    def fake_session_scope() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    monkeypatch.setattr(create_admin, "session_scope", fake_session_scope)


def _user(db_session: Session, username: str) -> User:
    db_session.expire_all()
    user = db_session.scalars(select(User).where(User.username == username)).one()
    return user


def test_creates_system_admin(db_session: Session) -> None:
    code = create_admin.main(
        ["--username", "first-admin", "--email", "first@example.test", "--password", PASSWORD]
    )

    assert code == 0
    user = _user(db_session, "first-admin")
    assert user.role == "admin"
    assert user.is_system_admin is True
    assert user.is_active is True


def test_promote_existing_makes_user_system_admin(db_session: Session) -> None:
    make_user(db_session, username="promote-me", role="viewer", is_system_admin=False)
    db_session.commit()

    code = create_admin.main(
        [
            "--username",
            "promote-me",
            "--email",
            "promote@example.test",
            "--password",
            PASSWORD,
            "--promote-existing",
        ]
    )

    assert code == 0
    user = _user(db_session, "promote-me")
    assert user.role == "admin"
    assert user.is_system_admin is True


def test_existing_user_is_not_touched_without_promote_flag(db_session: Session) -> None:
    make_user(db_session, username="keep-me", role="viewer", is_system_admin=False)
    db_session.commit()

    code = create_admin.main(
        ["--username", "keep-me", "--email", "keep@example.test", "--password", PASSWORD]
    )

    assert code == 1
    user = _user(db_session, "keep-me")
    assert user.role == "viewer"
    assert user.is_system_admin is False
