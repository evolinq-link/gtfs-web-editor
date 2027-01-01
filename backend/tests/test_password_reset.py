"""セルフサービス パスワードリセットのテスト。

メール送信(SES)はモックし、実際には送らない(`app/api/routers/auth.py` の
`_enqueue_password_reset_email` を差し替える。`test_gis_layer_api.py` の
`no_celery` と同じ「router の enqueue 関数を差し替える」型)。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.user import PasswordResetToken
from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, login, make_user

pytestmark = requires_db


@pytest.fixture(autouse=True)
def ses_configured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """既定でSES設定済みとして扱う。未設定を確かめるテストだけ個別に上書きする。"""
    monkeypatch.setenv("SES_SMTP_HOST", "email-smtp.ap-northeast-1.amazonaws.com")
    monkeypatch.setenv("SES_SMTP_PORT", "587")
    monkeypatch.setenv("SES_SMTP_USERNAME", "test-smtp-username")
    monkeypatch.setenv("SES_SMTP_PASSWORD", "test-smtp-password")
    monkeypatch.setenv("SES_FROM_ADDRESS", "no-reply@example.jp")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://gtfs.example.jp")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def enqueued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str]]:
    """メール送信の Celery タスクを積んだふりをして、引数だけ記録する。"""
    from app.api.routers import auth as auth_router

    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(
        auth_router,
        "_enqueue_password_reset_email",
        lambda user_id, token: calls.append((user_id, token)),
    )
    return calls


def _reset_token_for(db_session: Session, user_id: int) -> PasswordResetToken:
    token = db_session.scalars(
        select(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id)
        .order_by(PasswordResetToken.created_at.desc())
    ).first()
    assert token is not None
    return token


def test_request_reset_for_existing_active_user_enqueues_email(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    user = make_user(db_session, username="alice", email="alice@example.jp")
    db_session.commit()

    response = db_client.post(
        "/api/auth/password-reset/request", json={"email": "alice@example.jp"}
    )

    assert response.status_code == 200, response.text
    assert len(enqueued) == 1
    assert enqueued[0][0] == user.id


def test_request_reset_for_unknown_email_returns_same_response_without_enqueue(
    db_client: TestClient, enqueued: list[tuple[int, str]]
) -> None:
    response = db_client.post(
        "/api/auth/password-reset/request", json={"email": "nobody@example.jp"}
    )

    assert response.status_code == 200, response.text
    assert enqueued == []


def test_request_reset_for_inactive_user_returns_same_response_without_enqueue(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    make_user(db_session, username="inactive", email="inactive@example.jp", is_active=False)
    db_session.commit()

    response = db_client.post(
        "/api/auth/password-reset/request", json={"email": "inactive@example.jp"}
    )

    assert response.status_code == 200, response.text
    assert enqueued == []


def test_unknown_and_known_email_get_identical_response_body(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    """メールアドレスの存在有無を応答内容から推測できないことの回帰。"""
    make_user(db_session, username="bob", email="bob@example.jp")
    db_session.commit()

    known = db_client.post("/api/auth/password-reset/request", json={"email": "bob@example.jp"})
    unknown = db_client.post(
        "/api/auth/password-reset/request", json={"email": "nobody@example.jp"}
    )

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_request_reset_rejects_when_mail_not_configured(
    db_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SES_SMTP_USERNAME", "")
    get_settings.cache_clear()

    response = db_client.post(
        "/api/auth/password-reset/request", json={"email": "anyone@example.jp"}
    )

    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "MAIL_NOT_CONFIGURED"


def test_request_reset_is_rate_limited(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    make_user(db_session, username="carol", email="carol@example.jp")
    db_session.commit()

    limit = get_settings().password_reset_max_requests
    for _ in range(limit):
        response = db_client.post(
            "/api/auth/password-reset/request", json={"email": "carol@example.jp"}
        )
        assert response.status_code == 200

    over_limit = db_client.post(
        "/api/auth/password-reset/request", json={"email": "carol@example.jp"}
    )
    assert over_limit.status_code == 429


def test_confirm_reset_changes_password_and_revokes_all_sessions(
    db_app: object, db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    from fastapi.testclient import TestClient as Client

    make_user(db_session, username="dave", email="dave@example.jp")
    db_session.commit()

    # 既存のログイン済みセッションが、リセット後に切れることを確かめる
    victim_client = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    login(victim_client, "dave")
    assert victim_client.get("/api/auth/me").status_code == 200

    db_client.post("/api/auth/password-reset/request", json={"email": "dave@example.jp"})
    assert len(enqueued) == 1
    _, token = enqueued[0]

    response = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password-99"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["revoked_sessions"] >= 1

    assert victim_client.get("/api/auth/me").status_code == 401

    # 新パスワードでログインできる
    fresh = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    assert (
        fresh.post(
            "/api/auth/login",
            json={"username": "dave", "password": "brand-new-password-99"},
        ).status_code
        == 200
    )
    # 旧パスワードではもう入れない
    assert (
        fresh.post(
            "/api/auth/login", json={"username": "dave", "password": TEST_PASSWORD}
        ).status_code
        == 401
    )


def test_confirm_reset_rejects_used_token(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    make_user(db_session, username="erin", email="erin@example.jp")
    db_session.commit()

    db_client.post("/api/auth/password-reset/request", json={"email": "erin@example.jp"})
    _, token = enqueued[0]

    first = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password-99"},
    )
    assert first.status_code == 200, first.text

    second = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "another-new-password-1"},
    )
    assert second.status_code == 422
    assert second.json()["error"]["details"][0]["code"] == "RESET_TOKEN_INVALID"


def test_confirm_reset_invalidates_other_outstanding_tokens(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    make_user(db_session, username="erin2", email="erin2@example.jp")
    db_session.commit()

    db_client.post("/api/auth/password-reset/request", json={"email": "erin2@example.jp"})
    _, first_token = enqueued[-1]

    db_client.post("/api/auth/password-reset/request", json={"email": "erin2@example.jp"})
    _, second_token = enqueued[-1]

    first = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": first_token, "new_password": "brand-new-password-99"},
    )
    assert first.status_code == 200, first.text

    second = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": second_token, "new_password": "another-new-password-1"},
    )
    assert second.status_code == 422
    assert second.json()["error"]["details"][0]["code"] == "RESET_TOKEN_INVALID"


def test_confirm_reset_rejects_expired_token(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    user = make_user(db_session, username="frank", email="frank@example.jp")
    db_session.commit()

    db_client.post("/api/auth/password-reset/request", json={"email": "frank@example.jp"})
    _, token = enqueued[0]

    reset_token = _reset_token_for(db_session, user.id)
    reset_token.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    response = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "brand-new-password-99"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "RESET_TOKEN_EXPIRED"


def test_confirm_reset_rejects_unknown_token(db_client: TestClient) -> None:
    response = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": "not-a-real-token", "new_password": "brand-new-password-99"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "RESET_TOKEN_INVALID"


def test_confirm_reset_rejects_weak_password(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[int, str]]
) -> None:
    make_user(db_session, username="grace", email="grace@example.jp")
    db_session.commit()

    db_client.post("/api/auth/password-reset/request", json={"email": "grace@example.jp"})
    _, token = enqueued[0]

    response = db_client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "short"},
    )
    assert response.status_code == 422


def test_request_reset_returns_same_response_when_enqueue_fails(
    db_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routers import auth as auth_router

    make_user(db_session, username="henry", email="henry@example.jp")
    db_session.commit()

    def _raise_enqueue(_user_id: int, _token: str) -> None:
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(auth_router, "_enqueue_password_reset_email", _raise_enqueue)

    known = db_client.post("/api/auth/password-reset/request", json={"email": "henry@example.jp"})
    unknown = db_client.post(
        "/api/auth/password-reset/request", json={"email": "nobody@example.jp"}
    )

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
