"""ユーザー管理 API のテスト。

最後の admin を失う操作を防げているかが要点である。ここが抜けると、
誰も管理操作できないシステムになり DB を直接触るしか復旧手段がなくなる。
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, login, make_user

pytestmark = requires_db


def _login_admin(client: TestClient, session: Session, username: str = "root") -> int:
    user = make_user(session, username=username, role="admin")
    session.commit()
    login(client, username)
    return user.id


def test_editor_cannot_access_user_management(db_client: TestClient, db_session: Session) -> None:
    make_user(db_session, username="ed", role="editor")
    db_session.commit()
    login(db_client, "ed")

    assert db_client.get("/api/users").status_code == 403
    assert db_client.post("/api/users", json={}).status_code == 403


def test_admin_can_create_user(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)

    response = db_client.post(
        "/api/users",
        json={
            "username": "newbie",
            "email": "newbie@example.jp",
            "password": "a-strong-password-1",
            "role": "editor",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["username"] == "newbie"
    assert body["role"] == "editor"
    assert body["is_active"] is True
    # ハッシュを応答に含めない
    assert "password_hash" not in body
    assert "password" not in body


def test_admin_can_create_admin_user(db_client: TestClient, db_session: Session) -> None:
    """`role=admin` は `is_system_admin=true` を自動で伴う（CHECK 制約
    `system_admin_role_consistency` を満たさないと 500 になっていたバグの回帰）。"""
    _login_admin(db_client, db_session)

    response = db_client.post(
        "/api/users",
        json={
            "username": "new_admin",
            "email": "new_admin@example.jp",
            "password": "a-strong-password-1",
            "role": "admin",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["role"] == "admin"

    from app.repositories import user_repository

    created = user_repository.get_by_username(db_session, "new_admin")
    assert created is not None
    assert created.is_system_admin is True


def test_promoting_user_to_admin_sets_is_system_admin(
    db_client: TestClient, db_session: Session
) -> None:
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="to_be_admin", role="editor", is_system_admin=False)
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "role": "admin"},
    )

    assert response.status_code == 200, response.text
    db_session.refresh(target)
    assert target.is_system_admin is True


def test_created_user_can_login(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)
    db_client.post(
        "/api/users",
        json={
            "username": "newbie",
            "email": "newbie@example.jp",
            "password": "a-strong-password-1",
            "role": "viewer",
        },
    )

    # 別クライアントでログインできる
    response = db_client.post(
        "/api/auth/login",
        json={"username": "newbie", "password": "a-strong-password-1"},
    )
    assert response.status_code == 200


def test_weak_password_is_rejected_on_create(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)

    response = db_client.post(
        "/api/users",
        json={
            "username": "newbie",
            "email": "newbie@example.jp",
            "password": "short",
            "role": "viewer",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "TOO_SHORT"


def test_duplicate_username_is_case_insensitive(db_client: TestClient, db_session: Session) -> None:
    """`lower(username)` の UNIQUE により "Admin" と "admin" は併存しない。"""
    _login_admin(db_client, db_session, username="admin")

    response = db_client.post(
        "/api/users",
        json={
            "username": "ADMIN",
            "email": "other@example.jp",
            "password": "a-strong-password-1",
            "role": "viewer",
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_USERNAME"


def test_duplicate_email_is_rejected(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)
    make_user(db_session, username="taken", email="taken@example.jp")
    db_session.commit()

    response = db_client.post(
        "/api/users",
        json={
            "username": "another",
            "email": "TAKEN@example.jp",
            "password": "a-strong-password-1",
            "role": "viewer",
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_EMAIL"


def test_cannot_demote_last_admin(db_client: TestClient, db_session: Session) -> None:
    """最後の admin を降格させない。"""
    admin_id = _login_admin(db_client, db_session)
    other = make_user(db_session, username="second", role="admin")
    db_session.commit()

    # 自分以外の admin を降格するのは可能（自分が残る）
    demote_other = db_client.patch(
        f"/api/users/{other.id}", json={"version": other.version, "role": "viewer"}
    )
    assert demote_other.status_code == 200

    # これで admin は自分だけ。自分を降格しようとすると拒否される
    # （自分自身の変更禁止が先に効く）
    # version はログイン時の更新で進むため、決め打ちせず取得する
    current_version = db_client.get(f"/api/users/{admin_id}").json()["version"]
    response = db_client.patch(
        f"/api/users/{admin_id}", json={"version": current_version, "role": "viewer"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["details"]["reason"] == "self_role_change"


def test_cannot_deactivate_last_admin(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)
    victim = make_user(db_session, username="second", role="admin")
    db_session.commit()

    # 2 人居るうちの 1 人は無効化できる
    assert db_client.delete(f"/api/users/{victim.id}").status_code == 204

    # 無効化しても行は残る（物理削除しない）。有効な admin は 1 人になる。
    all_admins = db_client.get("/api/users?role=admin").json()["items"]
    active_admins = db_client.get("/api/users?role=admin&is_active=true").json()["items"]

    assert len(all_admins) == 2
    assert len(active_admins) == 1

    # 残った 1 人（自分）は無効化できない
    response = db_client.delete(f"/api/users/{active_admins[0]['id']}")
    assert response.status_code == 403


def test_cannot_deactivate_self(db_client: TestClient, db_session: Session) -> None:
    admin_id = _login_admin(db_client, db_session)

    response = db_client.delete(f"/api/users/{admin_id}")

    assert response.status_code == 403
    assert response.json()["error"]["details"]["reason"] == "self_deactivate"


def test_deactivate_is_soft_and_idempotent(db_client: TestClient, db_session: Session) -> None:
    """物理削除しない（設計書 E-7）。2 回呼んでも 204。"""
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="leaver", role="editor")
    db_session.commit()

    assert db_client.delete(f"/api/users/{target.id}").status_code == 204
    assert db_client.delete(f"/api/users/{target.id}").status_code == 204

    detail = db_client.get(f"/api/users/{target.id}").json()
    assert detail["is_active"] is False


def test_deactivation_revokes_sessions(
    db_app: object, db_client: TestClient, db_session: Session
) -> None:
    from fastapi.testclient import TestClient as Client

    _login_admin(db_client, db_session)
    target = make_user(db_session, username="leaver", role="editor")
    db_session.commit()

    victim_client = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    login(victim_client, "leaver")
    assert victim_client.get("/api/auth/me").status_code == 200

    db_client.delete(f"/api/users/{target.id}")

    assert victim_client.get("/api/auth/me").status_code == 401


def test_admin_password_reset_revokes_sessions(
    db_app: object, db_client: TestClient, db_session: Session
) -> None:
    from fastapi.testclient import TestClient as Client

    _login_admin(db_client, db_session)
    target = make_user(db_session, username="forgetful", role="editor")
    db_session.commit()

    target_client = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    login(target_client, "forgetful")

    response = db_client.post(
        f"/api/users/{target.id}/password", json={"new_password": "reset-password-99"}
    )

    assert response.status_code == 200
    assert response.json()["revoked"] >= 1
    assert target_client.get("/api/auth/me").status_code == 401

    # 新パスワードで入れる
    fresh = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    assert (
        fresh.post(
            "/api/auth/login",
            json={"username": "forgetful", "password": "reset-password-99"},
        ).status_code
        == 200
    )


def test_password_reset_clears_lockout(db_client: TestClient, db_session: Session) -> None:
    """ロックされた利用者を管理者が復旧できる。"""
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="locked", role="editor")
    db_session.commit()

    for _ in range(5):
        db_client.post("/api/auth/login", json={"username": "locked", "password": "wrong-x"})
    db_session.refresh(target)
    assert target.locked_until is not None

    db_client.post(f"/api/users/{target.id}/password", json={"new_password": "reset-password-99"})
    db_session.refresh(target)

    assert target.locked_until is None
    assert target.failed_login_count == 0


def test_list_sessions_shows_active_devices(
    db_app: object, db_client: TestClient, db_session: Session
) -> None:
    from fastapi.testclient import TestClient as Client

    _login_admin(db_client, db_session)
    target = make_user(db_session, username="worker", role="editor")
    db_session.commit()

    assert db_client.get(f"/api/users/{target.id}/sessions").json() == []

    worker_client = Client(db_app, raise_server_exceptions=False)  # type: ignore[arg-type]
    login(worker_client, "worker")

    sessions = db_client.get(f"/api/users/{target.id}/sessions").json()
    assert len(sessions) == 1
    assert sessions[0]["expires_at"] is not None

    revoked = db_client.delete(f"/api/users/{target.id}/sessions").json()
    assert revoked["revoked"] == 1
    assert worker_client.get("/api/auth/me").status_code == 401


def test_invalid_role_is_rejected(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)

    response = db_client.post(
        "/api/users",
        json={
            "username": "newbie",
            "email": "newbie@example.jp",
            "password": TEST_PASSWORD,
            "role": "superuser",
        },
    )

    assert response.status_code == 422


# --- is_system_admin -----------------------------------------------------------
# Project 所属チェックを免除するフラグ。role とは独立の軸で、長らく UI/API から
# 触れず DB を直接書き換えるしかなかったもの（要件レビューで追加）。


def test_admin_can_grant_is_system_admin(db_client: TestClient, db_session: Session) -> None:
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="auditor", role="viewer", is_system_admin=False)
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "is_system_admin": True},
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_system_admin"] is True
    db_session.refresh(target)
    assert target.is_system_admin is True
    # role はこの変更で変わらない（独立の軸であることの確認）
    assert target.role == "viewer"


def test_admin_can_revoke_is_system_admin_from_non_admin(
    db_client: TestClient, db_session: Session
) -> None:
    """`role != admin` なら is_system_admin=false にできる（正当な組み合わせ）。"""
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="auditor", role="viewer", is_system_admin=True)
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "is_system_admin": False},
    )

    assert response.status_code == 200, response.text
    db_session.refresh(target)
    assert target.is_system_admin is False


def test_cannot_revoke_is_system_admin_while_role_is_admin(
    db_client: TestClient, db_session: Session
) -> None:
    """CHECK 制約 system_admin_role_consistency と同じ片方向の強制。

    DB 制約違反による 500 ではなく、422 で分かりやすく拒否する。
    """
    _login_admin(db_client, db_session)
    target = make_user(db_session, username="another_admin", role="admin")
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "is_system_admin": False},
    )

    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert details[0]["code"] == "SYSTEM_ADMIN_REQUIRED_FOR_ADMIN_ROLE"

    db_session.refresh(target)
    assert target.is_system_admin is True


def test_cannot_change_own_is_system_admin(db_client: TestClient, db_session: Session) -> None:
    admin_id = _login_admin(db_client, db_session)
    make_user(db_session, username="second", role="admin")
    db_session.commit()

    current_version = db_client.get(f"/api/users/{admin_id}").json()["version"]
    response = db_client.patch(
        f"/api/users/{admin_id}",
        json={"version": current_version, "is_system_admin": False},
    )

    assert response.status_code == 403
    assert response.json()["error"]["details"]["reason"] == "self_system_admin_change"


def test_setting_is_system_admin_to_same_value_is_noop(
    db_client: TestClient, db_session: Session
) -> None:
    """変化が無いリクエストは自分自身に対してでも拒否しない（role の既存挙動と同じ）。"""
    admin_id = _login_admin(db_client, db_session)

    current_version = db_client.get(f"/api/users/{admin_id}").json()["version"]
    response = db_client.patch(
        f"/api/users/{admin_id}",
        json={"version": current_version, "is_system_admin": True},
    )

    assert response.status_code == 200, response.text


def test_is_system_admin_change_is_audited(db_client: TestClient, db_session: Session) -> None:
    """影響がシステム全体に及ぶため、この変更だけは audit_logs にも残す。"""
    from app.models.operations import AuditLog

    actor_id = _login_admin(db_client, db_session)
    target = make_user(db_session, username="auditor", role="viewer", is_system_admin=False)
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "is_system_admin": True},
    )
    assert response.status_code == 200, response.text

    log = db_session.query(AuditLog).filter_by(entity_type="users", entity_id=target.id).one()
    assert log.action == "UPDATE"
    assert log.user_id == actor_id
    assert log.project_id is None
    assert log.before_data == {"is_system_admin": False}
    assert log.after_data == {"is_system_admin": True}


def test_is_system_admin_unchanged_is_not_audited(
    db_client: TestClient, db_session: Session
) -> None:
    from app.models.operations import AuditLog

    _login_admin(db_client, db_session)
    target = make_user(db_session, username="stable", role="viewer", is_system_admin=False)
    db_session.commit()

    response = db_client.patch(
        f"/api/users/{target.id}",
        json={"version": target.version, "is_system_admin": False},
    )
    assert response.status_code == 200, response.text

    count = db_session.query(AuditLog).filter_by(entity_type="users", entity_id=target.id).count()
    assert count == 0


def test_list_users_flags_project_owners(db_client: TestClient, db_session: Session) -> None:
    """role がグローバルには viewer でも、自分の Project では owner なら分かる。

    オンラインサインアップは常に role="viewer" だが Project の owner になる
    （`signup_service.confirm_signup`）ため、一覧でそれが見えないと
    管理者が「閲覧専用のはずなのに編集できている」と誤解する。
    """
    from tests.factories import make_project, make_project_member

    _login_admin(db_client, db_session)
    owner = make_user(db_session, username="solo_owner", role="viewer")
    make_user(db_session, username="plain_viewer", role="viewer")
    project = make_project(db_session, name="solo_owner のプロジェクト")
    make_project_member(db_session, project=project, user=owner, role="owner")
    db_session.commit()

    response = db_client.get("/api/users", params={"page_size": 50})

    assert response.status_code == 200, response.text
    items = {item["username"]: item for item in response.json()["items"]}
    assert items["solo_owner"]["is_project_owner"] is True
    assert items["plain_viewer"]["is_project_owner"] is False
