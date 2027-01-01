"""CSRF 対策のテスト（要件48 / 設計書 I-1）。

DB を必要としない。CSRF はルーティングと認証より前に判定されるためである。
これは仕様としても正しい（CSRF は「セッションを持つブラウザを騙す」攻撃なので、
処理に入る前に弾くべき）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


def _set_session_cookie(client: TestClient, *, csrf: str | None) -> None:
    """ログイン済み状態の Cookie を模す。

    セッションの中身は検証しない（CSRF ミドルウェアは Cookie の存在だけを見る）。
    """
    settings = get_settings()
    client.cookies.set(settings.session_cookie_name, "dummy-session-token")
    if csrf is not None:
        client.cookies.set(settings.csrf_cookie_name, csrf)


def test_safe_methods_do_not_require_csrf(client: TestClient) -> None:
    _set_session_cookie(client, csrf="token-abc")

    response = client.get("/api/health/live")

    assert response.status_code == 200


def test_state_change_without_csrf_header_is_rejected(client: TestClient) -> None:
    _set_session_cookie(client, csrf="token-abc")

    response = client.post("/api/projects", json={"name": "x"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


def test_state_change_with_mismatched_csrf_is_rejected(client: TestClient) -> None:
    _set_session_cookie(client, csrf="token-abc")

    response = client.post(
        "/api/projects",
        json={"name": "x"},
        headers={get_settings().csrf_header_name: "token-different"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


def test_state_change_with_matching_csrf_passes_csrf_check(client: TestClient) -> None:
    """CSRF を通ると認証の段階へ進む。

    セッションはダミーなので 401 になる。403 CSRF_FAILED でないことが要点。
    """
    _set_session_cookie(client, csrf="token-abc")

    response = client.post(
        "/api/projects",
        json={"name": "x"},
        headers={get_settings().csrf_header_name: "token-abc"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_unauthenticated_state_change_skips_csrf(client: TestClient) -> None:
    """セッションが無いリクエストは CSRF の保護対象ではない。

    奪えるセッションが無いため。認可は各エンドポイントが 401 として弾く。
    """
    response = client.post("/api/projects", json={"name": "x"})

    assert response.status_code == 401


def test_login_is_exempt_from_double_submit(client: TestClient) -> None:
    """ログインは CSRF Cookie がまだ無いので double-submit を課さない。

    422（入力不足）になれば CSRF は通っている。
    """
    response = client.post("/api/auth/login", json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_cross_site_request_is_rejected(client: TestClient) -> None:
    """Sec-Fetch-Site: cross-site は無条件で拒否する。"""
    _set_session_cookie(client, csrf="token-abc")

    response = client.post(
        "/api/projects",
        json={"name": "x"},
        headers={
            get_settings().csrf_header_name: "token-abc",
            "Sec-Fetch-Site": "cross-site",
        },
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


def test_cross_origin_referer_is_rejected(client: TestClient) -> None:
    """Origin が一致しないリクエストを拒否する。"""
    _set_session_cookie(client, csrf="token-abc")

    response = client.post(
        "/api/projects",
        json={"name": "x"},
        headers={
            get_settings().csrf_header_name: "token-abc",
            "Origin": "https://evil.example",
        },
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


def test_login_also_rejects_cross_origin(client: TestClient) -> None:
    """ログインは double-submit を免除するが Origin 検証は課す。"""
    response = client.post(
        "/api/auth/login",
        json={"username": "a", "password": "b"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_all_state_changing_methods_are_covered(client: TestClient, method: str) -> None:
    """新しいメソッドを追加しても既定で守られることを確認する。"""
    _set_session_cookie(client, csrf="token-abc")

    response = client.request(method, "/api/projects/1", json={"name": "x"})

    # 405（メソッド未定義）でもよい。403 CSRF_FAILED か 405 のいずれかで、
    # 「CSRF 検証を通り抜けて処理された」状態にならないことが要点。
    assert response.status_code in (403, 405)
    if response.status_code == 403:
        assert response.json()["error"]["code"] == "CSRF_FAILED"
