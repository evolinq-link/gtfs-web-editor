"""経路探索エンジン(GraphHopper)の API キー — 利用者ごとの設定。

1つの鍵を全テナントで共有すると、無料枠・レート制限を奪い合う。そのため
API キーは `users.routing_api_key_encrypted`（可逆暗号化）に持ち、
アカウント設定画面から自分で登録・削除する（`PUT`/`DELETE
/api/auth/routing-key`）。ここでは以下を確かめる。

  - キー自体は応答に含まれない（書き込み専用。パスワードと同じ扱い）
  - 登録済みかどうかは `GET /api/auth/me` から見える
  - `ROUTING_ENGINE=graphhopper` でも、本人が鍵を登録していなければ
    `GET /api/routing/capabilities` は `configured: false`
  - 暗号化は可逆（`security/routing_key.py`）
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.security import routing_key
from tests.conftest import requires_db
from tests.factories import login_as

pytestmark = requires_db


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="routing_user", role="editor")
    return db_client


# =============================================================================
# 暗号化（DB へ平文で置かない）
# =============================================================================
def test_encrypt_decrypt_round_trips() -> None:
    ciphertext = routing_key.encrypt_api_key("gh-secret-key")

    assert ciphertext != "gh-secret-key"
    assert routing_key.decrypt_api_key(ciphertext) == "gh-secret-key"


# =============================================================================
# 自分の API キーの登録・削除（API 設計 3-1）
# =============================================================================
def test_set_routing_key_does_not_echo_the_key(client: TestClient, db_session: Session) -> None:
    response = client.put("/api/auth/routing-key", json={"api_key": "gh-secret-key"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["routing_api_key_configured"] is True
    # キー自体はどのフィールドにも出てこない
    assert "gh-secret-key" not in response.text


def test_set_routing_key_persists_encrypted(client: TestClient, db_session: Session) -> None:
    client.put("/api/auth/routing-key", json={"api_key": "gh-secret-key"})

    db_session.expire_all()
    from app.models.user import User

    user = db_session.query(User).filter_by(username="routing_user").one()
    assert user.routing_api_key_encrypted is not None
    assert user.routing_api_key_encrypted != "gh-secret-key"
    assert routing_key.decrypt_api_key(user.routing_api_key_encrypted) == "gh-secret-key"


def test_me_reports_configured_state(client: TestClient) -> None:
    before = client.get("/api/auth/me").json()
    assert before["user"]["routing_api_key_configured"] is False

    client.put("/api/auth/routing-key", json={"api_key": "gh-secret-key"})

    after = client.get("/api/auth/me").json()
    assert after["user"]["routing_api_key_configured"] is True


def test_clear_routing_key(client: TestClient) -> None:
    client.put("/api/auth/routing-key", json={"api_key": "gh-secret-key"})

    response = client.delete("/api/auth/routing-key")

    assert response.status_code == 200, response.text
    assert response.json()["user"]["routing_api_key_configured"] is False


def test_empty_key_is_rejected(client: TestClient) -> None:
    response = client.put("/api/auth/routing-key", json={"api_key": ""})

    assert response.status_code == 422


# =============================================================================
# 経路探索エンジンの利用可否は本人の鍵で決まる（システム設定だけでは足りない）
# =============================================================================
def test_capabilities_not_configured_without_user_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROUTING_ENGINE", "graphhopper")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        response = client.get("/api/routing/capabilities")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is False
        assert "API キー" in body["reason"]
    finally:
        get_settings.cache_clear()


def test_capabilities_configured_with_user_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROUTING_ENGINE", "graphhopper")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        client.put("/api/auth/routing-key", json={"api_key": "gh-secret-key"})

        response = client.get("/api/routing/capabilities")

        assert response.status_code == 200, response.text
        assert response.json()["configured"] is True
    finally:
        get_settings.cache_clear()
