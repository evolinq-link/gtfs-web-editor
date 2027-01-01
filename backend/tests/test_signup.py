"""オンラインサインアップのテスト。

`test_password_reset.py` と同じ型（メール送信はrouterのenqueue関数を
差し替えてモックする）。サインアップ固有の検証点は、確認完了時に
User・Project・ProjectMember(owner)がまとめて作られ、そのまま自動ログイン
（セッションCookie発行）されること。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import SignupRequest, User
from tests.conftest import requires_db
from tests.factories import make_user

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
def enqueued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """メール送信の Celery タスクを積んだふりをして、引数だけ記録する。"""
    from app.api.routers import auth as auth_router

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        auth_router, "_enqueue_signup_email", lambda email, token: calls.append((email, token))
    )
    return calls


def _signup_request_for(db_session: Session, email: str) -> SignupRequest:
    request = db_session.scalars(
        select(SignupRequest)
        .where(SignupRequest.email == email)
        .order_by(SignupRequest.created_at.desc())
    ).first()
    assert request is not None
    return request


def test_request_signup_for_new_email_enqueues_email(
    db_client: TestClient, enqueued: list[tuple[str, str]]
) -> None:
    response = db_client.post("/api/auth/signup/request", json={"email": "newcomer@example.jp"})

    assert response.status_code == 200, response.text
    assert len(enqueued) == 1
    assert enqueued[0][0] == "newcomer@example.jp"


def test_request_signup_for_existing_active_email_returns_same_response_without_enqueue(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    make_user(db_session, username="already", email="already@example.jp")
    db_session.commit()

    response = db_client.post("/api/auth/signup/request", json={"email": "already@example.jp"})

    assert response.status_code == 200, response.text
    assert enqueued == []


def test_unknown_and_known_email_get_identical_response_body(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    """メールアドレスの存在有無を応答内容から推測できないことの回帰。"""
    make_user(db_session, username="existingbob", email="existingbob@example.jp")
    db_session.commit()

    known = db_client.post("/api/auth/signup/request", json={"email": "existingbob@example.jp"})
    unknown = db_client.post("/api/auth/signup/request", json={"email": "brandnew@example.jp"})

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_request_signup_rejects_when_mail_not_configured(
    db_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SES_SMTP_USERNAME", "")
    get_settings.cache_clear()

    response = db_client.post("/api/auth/signup/request", json={"email": "anyone@example.jp"})

    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "MAIL_NOT_CONFIGURED"


def test_request_signup_is_rate_limited(
    db_client: TestClient, enqueued: list[tuple[str, str]]
) -> None:
    limit = get_settings().signup_max_requests
    for _ in range(limit):
        response = db_client.post(
            "/api/auth/signup/request", json={"email": "carol-signup@example.jp"}
        )
        assert response.status_code == 200

    over_limit = db_client.post(
        "/api/auth/signup/request", json={"email": "carol-signup@example.jp"}
    )
    assert over_limit.status_code == 429


def test_confirm_signup_creates_user_project_and_membership_and_logs_in(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    db_client.post("/api/auth/signup/request", json={"email": "newowner@example.jp"})
    assert len(enqueued) == 1
    _, token = enqueued[0]

    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "newowner",
            "password": "brand-new-password-99",
            "organization_name": "新しい事業者",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mfa_required"] is False
    assert body["user"]["username"] == "newowner"
    assert body["user"]["email"] == "newowner@example.jp"
    assert "gtfs_session" in response.cookies

    user = db_session.scalars(select(User).where(User.username == "newowner")).one()
    assert user.is_active is True
    assert user.role == "viewer"
    assert user.is_system_admin is False

    project = db_session.scalars(select(Project).where(Project.created_by == user.id)).one()
    assert project.name == "新しい事業者"
    assert project.plan == "free"

    member = db_session.scalars(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    ).one()
    assert member.role == "owner"

    # 続けてこのユーザーで /api/auth/me が引ける（自動ログイン済み）
    me = db_client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "newowner"


def test_confirm_signup_allows_duplicate_organization_name(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    """組織名は他の Project と重複してよい。衝突時は連番を付けて解決する
    （利用者が一意性を気にする必要はない）。"""
    db_client.post("/api/auth/signup/request", json={"email": "dup-org-1@example.jp"})
    _, token1 = enqueued[0]
    db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token1,
            "username": "duporgowner1",
            "password": "brand-new-password-99",
            "organization_name": "同じ名前の会社",
        },
    )

    db_client.post("/api/auth/signup/request", json={"email": "dup-org-2@example.jp"})
    _, token2 = enqueued[1]
    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token2,
            "username": "duporgowner2",
            "password": "brand-new-password-99",
            "organization_name": "同じ名前の会社",
        },
    )

    assert response.status_code == 200, response.text
    user2 = db_session.scalars(select(User).where(User.username == "duporgowner2")).one()
    project2 = db_session.scalars(select(Project).where(Project.created_by == user2.id)).one()
    assert project2.name == "同じ名前の会社 (2)"


def test_confirm_signup_rejects_used_token(
    db_client: TestClient, enqueued: list[tuple[str, str]]
) -> None:
    db_client.post("/api/auth/signup/request", json={"email": "erin-signup@example.jp"})
    _, token = enqueued[0]

    first = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "erinsignup",
            "password": "brand-new-password-99",
            "organization_name": "erin商店",
        },
    )
    assert first.status_code == 200, first.text

    second = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "erinsignup2",
            "password": "another-new-password-1",
            "organization_name": "erin商店2",
        },
    )
    assert second.status_code == 422
    assert second.json()["error"]["details"][0]["code"] == "SIGNUP_TOKEN_INVALID"


def test_confirm_signup_rejects_expired_token(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    db_client.post("/api/auth/signup/request", json={"email": "frank-signup@example.jp"})
    _, token = enqueued[0]

    signup_request = _signup_request_for(db_session, "frank-signup@example.jp")
    signup_request.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "franksignup",
            "password": "brand-new-password-99",
            "organization_name": "frank商店",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "SIGNUP_TOKEN_EXPIRED"


def test_confirm_signup_rejects_unknown_token(db_client: TestClient) -> None:
    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": "not-a-real-token",
            "username": "nobody-signup",
            "password": "brand-new-password-99",
            "organization_name": "nobody商店",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "SIGNUP_TOKEN_INVALID"


def test_confirm_signup_rejects_weak_password(
    db_client: TestClient, enqueued: list[tuple[str, str]]
) -> None:
    db_client.post("/api/auth/signup/request", json={"email": "grace-signup@example.jp"})
    _, token = enqueued[0]

    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "gracesignup",
            "password": "short",
            "organization_name": "grace商店",
        },
    )
    assert response.status_code == 422


def test_confirm_signup_rejects_duplicate_username(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    make_user(db_session, username="taken", email="taken-owner@example.jp")
    db_session.commit()

    db_client.post("/api/auth/signup/request", json={"email": "wants-taken@example.jp"})
    _, token = enqueued[0]

    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "taken",
            "password": "brand-new-password-99",
            "organization_name": "taken商店",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_USERNAME"


def test_request_signup_returns_same_response_when_enqueue_fails(
    db_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routers import auth as auth_router

    def _raise_enqueue(_email: str, _token: str) -> None:
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(auth_router, "_enqueue_signup_email", _raise_enqueue)

    known = db_client.post("/api/auth/signup/request", json={"email": "henry-signup@example.jp"})
    unknown = db_client.post(
        "/api/auth/signup/request", json={"email": "unknown-signup@example.jp"}
    )

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_request_signup_for_inactive_account_issues_no_token(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    """無効化されたアカウントのメールでも、トークンを発行しない（応答は同じ）。

    以前は発行してしまい、メールのリンクから最後まで進んだところで
    「このメールアドレスは使われています」で失敗していた。
    """
    make_user(db_session, username="retired", email="retired@example.jp", is_active=False)
    db_session.commit()

    response = db_client.post("/api/auth/signup/request", json={"email": "retired@example.jp"})
    fresh = db_client.post("/api/auth/signup/request", json={"email": "fresh@example.jp"})

    assert response.status_code == 200, response.text
    assert response.json() == fresh.json()
    assert [email for email, _ in enqueued] == ["fresh@example.jp"]


def test_confirm_signup_for_registered_email_does_not_leak_the_user_id(
    db_client: TestClient, db_session: Session, enqueued: list[tuple[str, str]]
) -> None:
    """受付後に同じメールのアカウントができていたら、409 と既存ユーザーの id ではなく案内を返す。"""
    db_client.post("/api/auth/signup/request", json={"email": "late@example.jp"})
    _, token = enqueued[0]
    make_user(db_session, username="late-owner", email="late@example.jp")
    db_session.commit()

    response = db_client.post(
        "/api/auth/signup/confirm",
        json={
            "token": token,
            "username": "late-newcomer",
            "password": "brand-new-password-99",
            "organization_name": "後から商店",
        },
    )

    assert response.status_code == 422, response.text
    body = response.json()["error"]
    assert body["details"][0]["code"] == "SIGNUP_EMAIL_REGISTERED"
    assert "conflicting_user_id" not in response.text
