"""アカウントの安全設定の変更が監査ログに残ることのテスト（受入条件 AC-19）。

MFA の有効化・無効化・端末記憶の一括解除、パスワードの変更・メールでの再設定、
経路探索 API キーの設定・削除を対象とする。失敗した操作は記録しないことも確かめる。
"""

from __future__ import annotations

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operations import AuditLog
from app.models.user import User
from app.services import password_reset_service
from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, enable_mfa, login, login_with_mfa, make_user

pytestmark = requires_db


def _user_logs(session: Session, user: User) -> list[AuditLog]:
    session.expire_all()
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "users", AuditLog.entity_id == user.id)
            .order_by(AuditLog.id)
        )
    )


def test_mfa_enable_and_disable_are_audited(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="audit-mfa")
    db_session.commit()
    login(db_client, "audit-mfa")

    setup = db_client.post("/api/auth/mfa/setup")
    secret = pyotp.parse_uri(setup.json()["provisioning_uri"]).secret

    # 誤ったコードでは有効化されず、記録も残らない
    wrong = db_client.post("/api/auth/mfa/confirm", json={"code": "000000"})
    assert wrong.status_code == 401
    assert _user_logs(db_session, user) == []

    confirm = db_client.post("/api/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()})
    assert confirm.status_code == 200, confirm.text

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["MFA を有効化"]
    assert logs[0].user_id == user.id
    assert logs[0].action == "UPDATE"
    assert logs[0].before_data == {"mfa_enabled": False}
    assert logs[0].after_data == {"mfa_enabled": True}
    # 復旧コードやシークレットは記録しない
    assert secret not in str(logs[0].after_data)

    # パスワードが違えば無効化されず、記録も増えない
    rejected = db_client.post("/api/auth/mfa/disable", json={"current_password": "wrong"})
    assert rejected.status_code == 401
    assert len(_user_logs(db_session, user)) == 1

    disable = db_client.post("/api/auth/mfa/disable", json={"current_password": TEST_PASSWORD})
    assert disable.status_code == 204

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["MFA を有効化", "MFA を無効化"]
    assert logs[1].after_data == {"mfa_enabled": False, "trusted_devices_revoked": 0}


def test_revoke_all_trusted_devices_is_audited(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="audit-trust")
    secret = enable_mfa(db_session, user)
    db_session.commit()
    login_with_mfa(db_client, "audit-trust", secret)

    response = db_client.post("/api/auth/mfa/trust/revoke-all")
    assert response.status_code == 200, response.text

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["記憶している端末をすべて解除"]
    assert logs[0].user_id == user.id
    assert logs[0].after_data == {"trusted_devices_revoked": response.json()["revoked"]}


def test_password_change_is_audited_without_password(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="audit-pw")
    db_session.commit()
    login(db_client, "audit-pw")

    wrong = db_client.post(
        "/api/auth/password",
        json={"current_password": "wrong", "new_password": "another-password-42"},
    )
    assert wrong.status_code == 401
    assert _user_logs(db_session, user) == []

    response = db_client.post(
        "/api/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "another-password-42"},
    )
    assert response.status_code == 200, response.text

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["パスワードを変更"]
    recorded = f"{logs[0].before_data}{logs[0].after_data}"
    assert "another-password-42" not in recorded
    assert TEST_PASSWORD not in recorded


def test_password_reset_by_email_is_audited(db_session: Session) -> None:
    user = make_user(db_session, username="audit-reset", email="audit-reset@example.jp")
    db_session.commit()

    issued = password_reset_service.request_reset(
        db_session, email="audit-reset@example.jp", ip_address=None
    )
    assert issued is not None
    _, token = issued
    assert _user_logs(db_session, user) == []

    password_reset_service.confirm_reset(db_session, token=token, new_password="reset-password-77")
    db_session.commit()

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["メールでパスワードを再設定"]
    assert logs[0].user_id == user.id
    assert "reset-password-77" not in str(logs[0].after_data)


def test_routing_key_changes_are_audited_without_key(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="audit-route")
    db_session.commit()
    login(db_client, "audit-route")

    put = db_client.put("/api/auth/routing-key", json={"api_key": "secret-routing-key-123"})
    assert put.status_code == 200, put.text
    delete = db_client.delete("/api/auth/routing-key")
    assert delete.status_code == 200, delete.text

    logs = _user_logs(db_session, user)
    assert [log.summary for log in logs] == ["経路探索 API キーを設定", "経路探索 API キーを削除"]
    assert all("secret-routing-key-123" not in str(log.after_data) for log in logs)
