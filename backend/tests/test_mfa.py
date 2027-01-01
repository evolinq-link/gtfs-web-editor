"""MFA(TOTP)のテスト。

`enable_mfa`(tests/factories.py)で既知のシークレットを使い、
`pyotp.TOTP(secret).now()` でその瞬間の正しいコードを計算してテストする。
実際の認証アプリの代わりに使う。
"""

from __future__ import annotations

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.user import MfaRecoveryCode, MfaTrustedDevice
from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, enable_mfa, login, login_with_mfa, make_user

pytestmark = requires_db


def _current_code(secret: str) -> str:
    return pyotp.TOTP(secret).now()


# --- 設定(要ログイン) --------------------------------------------------------


def test_setup_returns_provisioning_uri(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="alice")
    db_session.commit()
    login(db_client, "alice")

    response = db_client.post("/api/auth/mfa/setup")

    assert response.status_code == 200, response.text
    uri = response.json()["provisioning_uri"]
    assert uri.startswith("otpauth://totp/")
    assert user.mfa_enabled is False  # confirm するまでは有効化しない


def test_setup_rejects_when_already_enabled(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="bob")
    secret = enable_mfa(db_session, user)
    db_session.commit()
    login_with_mfa(db_client, "bob", secret)

    response = db_client.post("/api/auth/mfa/setup")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MFA_ALREADY_ENABLED"


def test_confirm_rejects_without_setup(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="carol")
    db_session.commit()
    login(db_client, "carol")

    response = db_client.post("/api/auth/mfa/confirm", json={"code": "123456"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MFA_SETUP_NOT_STARTED"


def test_confirm_with_correct_code_enables_mfa_and_returns_recovery_codes(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="dave")
    db_session.commit()
    login(db_client, "dave")

    setup = db_client.post("/api/auth/mfa/setup")
    uri = setup.json()["provisioning_uri"]
    secret = pyotp.parse_uri(uri).secret

    response = db_client.post("/api/auth/mfa/confirm", json={"code": _current_code(secret)})

    assert response.status_code == 200, response.text
    codes = response.json()["recovery_codes"]
    assert len(codes) == get_settings().mfa_recovery_code_count
    assert len(set(codes)) == len(codes)  # 重複が無い

    db_session.refresh(user)
    assert user.mfa_enabled is True


def test_confirm_with_wrong_code_does_not_enable_mfa(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="erin")
    db_session.commit()
    login(db_client, "erin")

    db_client.post("/api/auth/mfa/setup")
    response = db_client.post("/api/auth/mfa/confirm", json={"code": "000000"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"
    db_session.refresh(user)
    assert user.mfa_enabled is False


# --- ログイン(2段階) ---------------------------------------------------------


def test_login_with_mfa_enabled_returns_challenge_without_session(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="frank")
    enable_mfa(db_session, user)
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "frank", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mfa_required"] is True
    assert body["challenge_token"]
    assert body["trust_device_days"] == get_settings().mfa_trust_device_days
    assert "user" not in body or body["user"] is None
    assert "csrf_token" not in body or body["csrf_token"] is None

    # セッションはまだ発行されていない
    assert db_client.get("/api/auth/me").status_code == 401


def test_login_mfa_completes_with_correct_totp_code(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="grace")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "grace", "password": TEST_PASSWORD})
    challenge_token = first.json()["challenge_token"]

    response = db_client.post(
        "/api/auth/login/mfa",
        json={"challenge_token": challenge_token, "code": _current_code(secret)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mfa_required"] is False
    assert body["user"]["username"] == "grace"

    me = db_client.get("/api/auth/me")
    assert me.status_code == 200


def test_login_mfa_wrong_code_can_be_retried_with_same_challenge(
    db_client: TestClient, db_session: Session
) -> None:
    """打ち間違いだけで最初(ユーザー名・パスワード)からやり直させない。"""
    user = make_user(db_session, username="heidi")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "heidi", "password": TEST_PASSWORD})
    challenge_token = first.json()["challenge_token"]

    wrong = db_client.post(
        "/api/auth/login/mfa", json={"challenge_token": challenge_token, "code": "000000"}
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "INVALID_MFA_CODE"

    retry = db_client.post(
        "/api/auth/login/mfa",
        json={"challenge_token": challenge_token, "code": _current_code(secret)},
    )
    assert retry.status_code == 200, retry.text


def test_login_mfa_is_rate_limited(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="ivan")
    enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "ivan", "password": TEST_PASSWORD})
    challenge_token = first.json()["challenge_token"]

    limit = get_settings().mfa_max_verify_attempts
    for _ in range(limit):
        response = db_client.post(
            "/api/auth/login/mfa", json={"challenge_token": challenge_token, "code": "000000"}
        )
        assert response.status_code == 401

    over_limit = db_client.post(
        "/api/auth/login/mfa", json={"challenge_token": challenge_token, "code": "000000"}
    )
    assert over_limit.status_code == 429


def test_login_mfa_rejects_invalid_challenge_token(db_client: TestClient) -> None:
    response = db_client.post(
        "/api/auth/login/mfa", json={"challenge_token": "not-a-real-token", "code": "000000"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "MFA_CHALLENGE_INVALID"


def test_login_mfa_recovery_code_works_once(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="judy")
    login(db_client, "judy")
    setup = db_client.post("/api/auth/mfa/setup")
    secret = pyotp.parse_uri(setup.json()["provisioning_uri"]).secret
    confirm = db_client.post("/api/auth/mfa/confirm", json={"code": _current_code(secret)})
    recovery_code = confirm.json()["recovery_codes"][0]

    db_client.post("/api/auth/logout")

    # 1回目: 復旧コードでログインできる
    first_login = db_client.post(
        "/api/auth/login", json={"username": "judy", "password": TEST_PASSWORD}
    )
    first_challenge = first_login.json()["challenge_token"]
    first_result = db_client.post(
        "/api/auth/login/mfa",
        json={"challenge_token": first_challenge, "code": recovery_code},
    )
    assert first_result.status_code == 200, first_result.text

    db_client.post("/api/auth/logout")

    # 2回目: 同じ復旧コードは使えない
    second_login = db_client.post(
        "/api/auth/login", json={"username": "judy", "password": TEST_PASSWORD}
    )
    second_challenge = second_login.json()["challenge_token"]
    second_result = db_client.post(
        "/api/auth/login/mfa",
        json={"challenge_token": second_challenge, "code": recovery_code},
    )
    assert second_result.status_code == 401
    assert second_result.json()["error"]["code"] == "INVALID_MFA_CODE"


# --- 無効化 -------------------------------------------------------------------


def test_disable_mfa_requires_correct_current_password(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="kevin")
    secret = enable_mfa(db_session, user)
    db_session.commit()
    login_with_mfa(db_client, "kevin", secret)

    wrong = db_client.post("/api/auth/mfa/disable", json={"current_password": "wrong-password"})
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"

    db_session.refresh(user)
    assert user.mfa_enabled is True

    response = db_client.post("/api/auth/mfa/disable", json={"current_password": TEST_PASSWORD})
    assert response.status_code == 204

    db_session.refresh(user)
    assert user.mfa_secret_encrypted is None
    assert user.mfa_enabled is False


def test_disable_mfa_clears_recovery_codes_and_removes_login_challenge(
    db_client: TestClient, db_session: Session
) -> None:
    user = make_user(db_session, username="laura")
    login(db_client, "laura")
    setup = db_client.post("/api/auth/mfa/setup")
    secret = pyotp.parse_uri(setup.json()["provisioning_uri"]).secret
    db_client.post("/api/auth/mfa/confirm", json={"code": _current_code(secret)})

    db_client.post("/api/auth/mfa/disable", json={"current_password": TEST_PASSWORD})

    remaining = db_session.scalars(
        select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id)
    ).all()
    assert remaining == []

    # 無効化後は、次のログインでMFAを要求しない
    db_client.post("/api/auth/logout")
    response = db_client.post(
        "/api/auth/login", json={"username": "laura", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["mfa_required"] is False


def test_mfa_flag_appears_in_me_response(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="mallory")
    enable_mfa(db_session, user)
    db_session.commit()

    # MFA有効なので通常ログインではセッションが取れない。無効化前提の別ユーザーで
    # ログインし、対象ユーザーの情報そのものは admin ユーザー管理APIで確認する。
    _login_admin = make_user(db_session, username="mallory_admin", role="admin")
    db_session.commit()
    login(db_client, "mallory_admin")

    response = db_client.get(f"/api/users/{user.id}")
    assert response.status_code == 200
    assert response.json()["mfa_enabled"] is True


# --- この端末を記憶する ---------------------------------------------------------


def test_remember_device_sets_trust_cookie(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="nathan")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post(
        "/api/auth/login", json={"username": "nathan", "password": TEST_PASSWORD}
    )
    challenge_token = first.json()["challenge_token"]

    response = db_client.post(
        "/api/auth/login/mfa",
        json={
            "challenge_token": challenge_token,
            "code": _current_code(secret),
            "remember_device": True,
        },
    )

    assert response.status_code == 200, response.text
    cookies = response.headers.get_list("set-cookie")
    trust_cookie = next(
        (c for c in cookies if c.startswith(get_settings().mfa_trust_cookie_name)), None
    )
    assert trust_cookie is not None
    assert "HttpOnly" in trust_cookie

    remaining = db_session.scalars(
        select(MfaTrustedDevice).where(MfaTrustedDevice.user_id == user.id)
    ).all()
    assert len(remaining) == 1


def test_trust_device_days_follows_the_setting(
    db_client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """画面の「N日間記憶する」は設定値から出す（以前は「30日間」と固定の表記だった）。"""
    monkeypatch.setattr(get_settings(), "mfa_trust_device_days", 7)
    user = make_user(db_session, username="trust_days")
    enable_mfa(db_session, user)
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "trust_days", "password": TEST_PASSWORD}
    )

    assert response.json()["trust_device_days"] == 7


def test_trusted_device_skips_mfa_on_next_login(db_client: TestClient, db_session: Session) -> None:
    """同じブラウザ(Cookieを保持する同じクライアント)なら、ログアウト後の
    再ログインでもMFAコード入力を省略できる。"""
    user = make_user(db_session, username="olivia")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post(
        "/api/auth/login", json={"username": "olivia", "password": TEST_PASSWORD}
    )
    challenge_token = first.json()["challenge_token"]
    db_client.post(
        "/api/auth/login/mfa",
        json={
            "challenge_token": challenge_token,
            "code": _current_code(secret),
            "remember_device": True,
        },
    )

    db_client.post("/api/auth/logout")

    response = db_client.post(
        "/api/auth/login", json={"username": "olivia", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert response.json()["mfa_required"] is False
    assert db_client.get("/api/auth/me").status_code == 200


def test_untrusted_device_still_requires_mfa(
    db_app: object, db_client: TestClient, db_session: Session
) -> None:
    """別のブラウザ(Cookie無し)は、他の端末が記憶されていてもMFAを求められる。"""
    from fastapi.testclient import TestClient as Client

    user = make_user(db_session, username="peter")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "peter", "password": TEST_PASSWORD})
    db_client.post(
        "/api/auth/login/mfa",
        json={
            "challenge_token": first.json()["challenge_token"],
            "code": _current_code(secret),
            "remember_device": True,
        },
    )

    other_client = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    response = other_client.post(
        "/api/auth/login", json={"username": "peter", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert response.json()["mfa_required"] is True


def test_revoke_all_trusted_devices(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="quinn")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "quinn", "password": TEST_PASSWORD})
    csrf_token = db_client.post(
        "/api/auth/login/mfa",
        json={
            "challenge_token": first.json()["challenge_token"],
            "code": _current_code(secret),
            "remember_device": True,
        },
    ).json()["csrf_token"]
    db_client.headers[get_settings().csrf_header_name] = csrf_token

    revoke = db_client.post("/api/auth/mfa/trust/revoke-all")
    assert revoke.status_code == 200, revoke.text
    assert revoke.json()["revoked"] == 1

    db_client.post("/api/auth/logout")
    response = db_client.post(
        "/api/auth/login", json={"username": "quinn", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert response.json()["mfa_required"] is True


def test_disabling_mfa_revokes_trusted_devices(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="ruth")
    secret = enable_mfa(db_session, user)
    db_session.commit()

    first = db_client.post("/api/auth/login", json={"username": "ruth", "password": TEST_PASSWORD})
    csrf_token = db_client.post(
        "/api/auth/login/mfa",
        json={
            "challenge_token": first.json()["challenge_token"],
            "code": _current_code(secret),
            "remember_device": True,
        },
    ).json()["csrf_token"]
    db_client.headers[get_settings().csrf_header_name] = csrf_token

    db_client.post("/api/auth/mfa/disable", json={"current_password": TEST_PASSWORD})

    remaining = db_session.scalars(
        select(MfaTrustedDevice).where(
            MfaTrustedDevice.user_id == user.id, MfaTrustedDevice.revoked_at.is_(None)
        )
    ).all()
    assert remaining == []
