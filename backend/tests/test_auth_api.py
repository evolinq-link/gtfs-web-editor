"""認証 API のテスト。"""

from __future__ import annotations

from typing import cast

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip
from app.config import get_settings
from app.repositories import session_repository
from app.security.tokens import hash_token
from tests.conftest import _clear_rate_limit_keys, requires_db
from tests.factories import TEST_PASSWORD, login, make_user

pytestmark = requires_db


def test_login_sets_httponly_session_and_readable_csrf_cookie(
    db_client: TestClient, db_session: Session
) -> None:
    """セッションは HttpOnly、CSRF は JS から読める（設計書 I-1）。"""
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    settings = get_settings()

    response = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(settings.session_cookie_name))
    csrf_cookie = next(c for c in cookies if c.startswith(settings.csrf_cookie_name))

    assert "HttpOnly" in session_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "SameSite=lax" in session_cookie.lower().replace("samesite=lax", "SameSite=lax")


def test_login_does_not_store_plaintext_token(db_client: TestClient, db_session: Session) -> None:
    """DB にはトークンの SHA-256 だけが入る（設計書 E-2）。

    ここが崩れると、DB 漏洩でセッションを乗っ取れるようになる。
    """
    make_user(db_session, username="alice", role="admin")
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD}
    )
    plaintext = response.cookies[get_settings().session_cookie_name]

    # 平文そのものでは引けない
    assert session_repository.get_by_token_hash(db_session, plaintext) is None

    # ハッシュでのみ引ける
    stored = session_repository.get_by_token_hash(db_session, hash_token(plaintext))
    assert stored is not None
    assert stored.token_hash != plaintext
    assert len(stored.token_hash) == 64


def test_login_with_email_instead_of_username(db_client: TestClient, db_session: Session) -> None:
    """ユーザー名だけでなくメールアドレスでもログインできる。"""
    make_user(db_session, username="alice", email="alice@example.jp")
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "alice@example.jp", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["username"] == "alice"


def test_login_email_lookup_is_case_insensitive(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="bob", email="Bob@Example.JP")
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "bob@example.jp", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200, response.text


def test_login_prefers_username_match_over_email_match(
    db_client: TestClient, db_session: Session
) -> None:
    """ユーザー名がメールアドレス形式で、別ユーザーのメールアドレスと衝突する
    場合は、ユーザー名側の一致を優先する（`get_by_username_or_email` の設計。
    ユーザー名は admin が任意の文字列で作成できるため、稀にこの衝突が起こりうる）。
    """
    make_user(
        db_session,
        username="target@example.jp",
        email="target-user@example.test",
        password="password-for-target-1",
    )
    make_user(
        db_session,
        username="other",
        email="target@example.jp",
        password="password-for-other-1",
    )
    db_session.commit()

    response = db_client.post(
        "/api/auth/login",
        json={"username": "target@example.jp", "password": "password-for-target-1"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["username"] == "target@example.jp"


def test_login_with_wrong_password_returns_generic_error(
    db_client: TestClient, db_session: Session
) -> None:
    """ユーザー名の存在有無を応答で区別しない（設計書 I-1）。"""
    make_user(db_session, username="alice", role="admin")
    db_session.commit()

    wrong_password = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": "wrong-password-x"}
    )
    unknown_user = db_client.post(
        "/api/auth/login", json={"username": "nobody", "password": "wrong-password-x"}
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert unknown_user.json()["error"]["code"] == "INVALID_CREDENTIALS"
    # メッセージも同一であること
    assert wrong_password.json()["error"]["message"] == unknown_user.json()["error"]["message"]


def test_inactive_user_cannot_login(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="alice", role="admin", is_active=False)
    db_session.commit()

    response = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "ACCOUNT_INACTIVE"


def test_account_locks_after_repeated_failures(db_client: TestClient, db_session: Session) -> None:
    """既定 5 回で 15 分ロック（要件48）。

    防御は 2 層ある。
      1. レート制限（Redis / IP + username 単位）— **先に評価される**
      2. アカウントロック（DB / username 単位）

    1 は同じ経路からの連打を止め、2 は時間や IP を変えた試行に効く。
    ここでは 2 が確実に発動していることを、1 を取り除いた状態で確認する。
    """
    user = make_user(db_session, username="alice", role="admin")
    db_session.commit()

    for _ in range(5):
        db_client.post(
            "/api/auth/login", json={"username": "alice", "password": "wrong-password-x"}
        )

    db_session.refresh(user)
    assert user.locked_until is not None

    # 直後の試行はレート制限で弾かれる（1 層目）
    immediate = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD}
    )
    assert immediate.status_code == 429
    assert immediate.json()["error"]["code"] == "RATE_LIMITED"
    assert immediate.json()["error"]["details"]["retry_after_seconds"] > 0

    # レート制限を解いても、正しいパスワードでは入れない（2 層目）
    _clear_rate_limit_keys()
    locked = db_client.post(
        "/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD}
    )
    assert locked.status_code == 401
    assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"
    assert "details" not in locked.json()["error"] or (
        "locked_until" not in locked.json()["error"].get("details", {})
    )


def test_forged_x_forwarded_for_cannot_evade_the_login_rate_limit(
    db_client: TestClient, db_session: Session
) -> None:
    """信頼しない経路からの `X-Forwarded-For` はレート制限に使わない。

    レート制限のキーは username と IP の組（`login_rate_limit_key`）。この
    ヘッダを無条件に信じると、リクエストのたびに違う IP を名乗るだけで
    毎回新しいバケットになり、5 回までの制限を無限に回避できてしまう。
    ここではテストのリクエスト元は信頼するプロキシの一覧に無いので、
    ヘッダを変えても同じ（IP 不明の）バケットに積み上がることを確かめる。
    """
    make_user(db_session, username="alice", role="admin")
    db_session.commit()

    for i in range(5):
        db_client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "wrong-password-x"},
            headers={"X-Forwarded-For": f"203.0.113.{i}"},  # 試行のたびに偽装
        )

    immediate = db_client.post(
        "/api/auth/login",
        json={"username": "alice", "password": TEST_PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert immediate.status_code == 429
    assert immediate.json()["error"]["code"] == "RATE_LIMITED"


class _FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class _FakeRequest:
    """`get_client_ip` が読む属性（`client.host` / `headers.get`）だけを持つ。"""

    def __init__(self, *, client_host: str | None, forwarded_for: str | None = None) -> None:
        self.client = _FakeClient(client_host) if client_host is not None else None
        self._forwarded_for = forwarded_for

    class _Headers:
        def __init__(self, forwarded_for: str | None) -> None:
            self._forwarded_for = forwarded_for

        def get(self, key: str) -> str | None:
            assert key == "x-forwarded-for"
            return self._forwarded_for

    @property
    def headers(self) -> _FakeRequest._Headers:
        return _FakeRequest._Headers(self._forwarded_for)


def _as_request(fake: _FakeRequest) -> Request:
    """`get_client_ip` が読む属性だけを揃えたスタブを `Request` として渡す。"""
    return cast(Request, fake)


def test_get_client_ip_uses_forwarded_for_only_via_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """信頼するプロキシ経由のときだけ `X-Forwarded-For` を採用する。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "trusted_proxies", ["10.0.0.0/24"])

    # 信頼するプロキシ（10.0.0.5）経由 → ヘッダの末尾（プロキシが見た相手）を使う
    trusted = _FakeRequest(client_host="10.0.0.5", forwarded_for="198.51.100.1, 10.0.0.9")
    assert get_client_ip(_as_request(trusted)) == "10.0.0.9"

    # 信頼しない相手（203.0.113.1）から届いたヘッダは無視し、接続元をそのまま使う
    untrusted = _FakeRequest(client_host="203.0.113.1", forwarded_for="198.51.100.1")
    assert get_client_ip(_as_request(untrusted)) == "203.0.113.1"


def test_get_client_ip_returns_none_when_nothing_is_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """接続元もヘッダも IP として読めなければ None（500 にしない）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "trusted_proxies", ["10.0.0.0/24"])

    # 信頼するプロキシ経由でも、ヘッダが読めなければ接続元へ落ちる（None にしない）
    fallback = _FakeRequest(client_host="10.0.0.5", forwarded_for="not-an-ip")
    assert get_client_ip(_as_request(fallback)) == "10.0.0.5"

    # 接続元そのものが IP として読めず、ヘッダも無ければ None
    both_invalid = _FakeRequest(client_host="not-a-real-ip", forwarded_for=None)
    assert get_client_ip(_as_request(both_invalid)) is None

    # 接続情報自体が無い場合も None
    assert get_client_ip(_as_request(_FakeRequest(client_host=None))) is None


def test_successful_login_resets_failure_count(db_client: TestClient, db_session: Session) -> None:
    user = make_user(db_session, username="alice", role="admin")
    db_session.commit()

    db_client.post("/api/auth/login", json={"username": "alice", "password": "wrong-x1"})
    db_client.post("/api/auth/login", json={"username": "alice", "password": TEST_PASSWORD})

    db_session.refresh(user)
    assert user.failed_login_count == 0
    assert user.last_login_at is not None


def test_me_returns_permission_flags_not_role_only(
    db_client: TestClient, db_session: Session
) -> None:
    """フロントが Role 文字列で分岐しないための契約（API 設計 3-1）。"""
    make_user(db_session, username="ed", role="editor")
    db_session.commit()
    login(db_client, "ed")

    response = db_client.get("/api/auth/me")

    assert response.status_code == 200
    body = response.json()
    permissions = body["permissions"]

    assert body["user"]["role"] == "editor"
    assert permissions["edit_gtfs"] is True
    assert permissions["import"] is True  # wire 名は "import"
    assert permissions["use_routing"] is True
    assert permissions["manage_users"] is False
    assert permissions["manage_projects"] is False


def test_viewer_has_no_write_permissions(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="vi", role="viewer")
    db_session.commit()
    login(db_client, "vi")

    permissions = db_client.get("/api/auth/me").json()["permissions"]

    assert not any(permissions.values())


def test_admin_has_all_permissions(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="ad", role="admin")
    db_session.commit()
    login(db_client, "ad")

    permissions = db_client.get("/api/auth/me").json()["permissions"]

    assert all(permissions.values())


def test_me_requires_authentication(db_client: TestClient) -> None:
    response = db_client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_logout_invalidates_session(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    login(db_client, "alice")

    assert db_client.get("/api/auth/me").status_code == 200

    logout = db_client.post("/api/auth/logout")
    assert logout.status_code == 204

    # Cookie は消えているが、消えていなくても失効しているので 401
    assert db_client.get("/api/auth/me").status_code == 401


def test_logout_response_clears_session_cookies(db_client: TestClient, db_session: Session) -> None:
    """logout のレスポンス自体に Cookie 削除の Set-Cookie が含まれること。

    以前は `_clear_session_cookies` で削除を設定した `response` を捨てて、
    別の新しい `Response` を返していたため、レスポンスからは Set-Cookie が
    消えていた（ブラウザ側で Cookie が残り、次回アクセスまで消えない）。
    """
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    login(db_client, "alice")
    settings = get_settings()

    logout = db_client.post("/api/auth/logout")

    assert logout.status_code == 204
    cookies = logout.headers.get_list("set-cookie")
    session_cookie = next((c for c in cookies if c.startswith(settings.session_cookie_name)), None)
    csrf_cookie = next((c for c in cookies if c.startswith(settings.csrf_cookie_name)), None)

    assert session_cookie is not None, "session Cookie の削除ヘッダが無い"
    assert csrf_cookie is not None, "CSRF Cookie の削除ヘッダが無い"
    # 削除は Max-Age=0（かつ空値）で表現される
    assert "max-age=0" in session_cookie.lower()
    assert "max-age=0" in csrf_cookie.lower()


def test_deactivating_user_kills_live_session(db_client: TestClient, db_session: Session) -> None:
    """無効化した利用者のセッションが即座に効かなくなる。"""
    user = make_user(db_session, username="alice", role="editor")
    db_session.commit()
    login(db_client, "alice")
    assert db_client.get("/api/auth/me").status_code == 200

    user.is_active = False
    db_session.commit()

    assert db_client.get("/api/auth/me").status_code == 401


def test_password_change_revokes_other_sessions(
    db_app: object, db_client: TestClient, db_session: Session
) -> None:
    """パスワード変更で他端末を追い出す。自分のセッションは残る。"""
    from fastapi.testclient import TestClient as Client

    make_user(db_session, username="alice", role="admin")
    db_session.commit()

    # 2 つ目の端末
    other = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    login(other, "alice")
    assert other.get("/api/auth/me").status_code == 200

    login(db_client, "alice")
    response = db_client.post(
        "/api/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "new-password-5678"},
    )

    assert response.status_code == 200
    assert response.json()["revoked_sessions"] >= 1
    # 自分は継続
    assert db_client.get("/api/auth/me").status_code == 200
    # 他端末は切られる
    assert other.get("/api/auth/me").status_code == 401


def test_password_change_requires_current_password(
    db_client: TestClient, db_session: Session
) -> None:
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    login(db_client, "alice")

    response = db_client.post(
        "/api/auth/password",
        json={"current_password": "wrong-one-here", "new_password": "new-password-5678"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_password_change_rejects_same_password(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    login(db_client, "alice")

    response = db_client.post(
        "/api/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": TEST_PASSWORD},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "SAME_AS_CURRENT"


def test_password_change_enforces_minimum_length(
    db_client: TestClient, db_session: Session
) -> None:
    make_user(db_session, username="alice", role="admin")
    db_session.commit()
    login(db_client, "alice")

    response = db_client.post(
        "/api/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "short"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "TOO_SHORT"
