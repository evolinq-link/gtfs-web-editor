"""reCAPTCHA v2 検証のテスト（未ログイン向けエンドポイントのスパム対策）。

`RecaptchaClient.verify` を差し替える（`test_ses_client.py` と同じ「外部呼び出し
を差し替える」型）。ログイン・サインアップ要求・パスワードリセット要求の
3エンドポイントが同じ共通ヘルパー（`app/api/routers/auth.py::_verify_recaptcha`）
を通るため、4通りの分岐（未構成/成功/失敗/Google側エラー）は最も単純な
ログインで厚めに確かめ、他の2エンドポイントは同じ配線になっていることの
確認に留める。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, make_user

pytestmark = requires_db


@pytest.fixture
def user(db_session: Session) -> None:
    make_user(db_session, username="captcha-user", email="captcha-user@example.jp")
    db_session.commit()


def _login(client: TestClient, **extra: str) -> Any:
    return client.post(
        "/api/auth/login",
        json={"username": "captcha-user", "password": TEST_PASSWORD, **extra},
    )


def test_login_succeeds_without_token_when_recaptcha_not_configured(
    db_client: TestClient, user: None
) -> None:
    assert get_settings().recaptcha_configured is False
    response = _login(db_client)
    assert response.status_code == 200, response.text


@pytest.fixture
def recaptcha_configured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("RECAPTCHA_SITE_KEY", "test-site-key")
    monkeypatch.setenv("RECAPTCHA_SECRET_KEY", "test-secret-key")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _mock_verify(
    monkeypatch: pytest.MonkeyPatch, result: bool | None
) -> list[tuple[str, str | None]]:
    """`get_recaptcha_client()` を差し替え、呼び出し引数を記録する。"""
    from app.api.routers import auth as auth_router

    calls: list[tuple[str, str | None]] = []

    class FakeClient:
        def verify(self, token: str, *, remote_ip: str | None) -> bool | None:
            calls.append((token, remote_ip))
            return result

    monkeypatch.setattr(auth_router, "get_recaptcha_client", lambda: FakeClient())
    return calls


def test_login_succeeds_when_recaptcha_passes(
    db_client: TestClient, user: None, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _mock_verify(monkeypatch, True)

    response = _login(db_client, recaptcha_token="a-valid-token")

    assert response.status_code == 200, response.text
    assert calls == [("a-valid-token", None)]


def test_login_rejects_when_recaptcha_fails(
    db_client: TestClient, user: None, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_verify(monkeypatch, False)

    response = _login(db_client, recaptcha_token="a-bad-token")

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "RECAPTCHA_FAILED"


def test_login_rejects_when_recaptcha_token_missing(
    db_client: TestClient, user: None, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """既定値の空文字は、構成済みのときは実質「未入力」として拒否される。"""
    _mock_verify(monkeypatch, False)

    response = _login(db_client)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "RECAPTCHA_FAILED"


def test_login_fails_open_when_recaptcha_service_unreachable(
    db_client: TestClient, user: None, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Google側に到達できない(`verify`が`None`)ときは、検証をスキップして通す。"""
    _mock_verify(monkeypatch, None)

    response = _login(db_client, recaptcha_token="whatever")

    assert response.status_code == 200, response.text


def test_signup_request_uses_the_same_recaptcha_check(
    db_client: TestClient, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SES_SMTP_HOST", "email-smtp.ap-northeast-1.amazonaws.com")
    monkeypatch.setenv("SES_SMTP_PORT", "587")
    monkeypatch.setenv("SES_SMTP_USERNAME", "test-smtp-username")
    monkeypatch.setenv("SES_SMTP_PASSWORD", "test-smtp-password")
    monkeypatch.setenv("SES_FROM_ADDRESS", "no-reply@example.jp")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://gtfs.example.jp")
    get_settings.cache_clear()
    _mock_verify(monkeypatch, False)

    response = db_client.post(
        "/api/auth/signup/request",
        json={"email": "newcomer-captcha@example.jp", "recaptcha_token": "bad"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "RECAPTCHA_FAILED"


def test_password_reset_request_uses_the_same_recaptcha_check(
    db_client: TestClient, recaptcha_configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SES_SMTP_HOST", "email-smtp.ap-northeast-1.amazonaws.com")
    monkeypatch.setenv("SES_SMTP_PORT", "587")
    monkeypatch.setenv("SES_SMTP_USERNAME", "test-smtp-username")
    monkeypatch.setenv("SES_SMTP_PASSWORD", "test-smtp-password")
    monkeypatch.setenv("SES_FROM_ADDRESS", "no-reply@example.jp")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://gtfs.example.jp")
    get_settings.cache_clear()
    _mock_verify(monkeypatch, False)

    response = db_client.post(
        "/api/auth/password-reset/request",
        json={"email": "someone-captcha@example.jp", "recaptcha_token": "bad"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "RECAPTCHA_FAILED"
