"""ユーザー・Project・Dataset・GIS レイヤの管理操作が監査ログに残ること（受入条件 AC-19）。

記録漏れの検出そのものは `tests/audit_coverage.py` が API のテスト全体で行う。
ここでは記録の中身（誰が・何を・どう変えたか、秘密の値を含まないこと）と、
検出の仕組みが働くことを確かめる。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.gis_layer import GisImportBatch
from app.models.operations import AuditLog
from app.services import audit_service, user_service
from tests.audit_coverage import NOT_AUDITED, _endpoints
from tests.conftest import requires_db
from tests.factories import login_as, make_project, make_user

pytestmark = requires_db

NEW_PASSWORD = "Another-password-9876"


@pytest.fixture
def admin(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="audit_admin", role="admin")
    return db_client


def logs(session: Session, entity_type: str, entity_id: int) -> list[AuditLog]:
    session.expire_all()
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
            .order_by(AuditLog.id)
        )
    )


def test_user_management_is_audited_without_secrets(admin: TestClient, db_session: Session) -> None:
    created = admin.post(
        "/api/users",
        json={
            "username": "audited",
            "email": "audited@example.com",
            "password": "First-password-1234",
            "role": "viewer",
        },
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]
    path = f"/api/users/{user_id}"

    changed = admin.patch(path, json={"version": created.json()["version"], "role": "editor"})
    assert changed.status_code == 200, changed.text
    reset = admin.post(f"{path}/password", json={"new_password": NEW_PASSWORD})
    assert reset.is_success, reset.text
    assert admin.delete(f"{path}/sessions").is_success
    assert admin.delete(path).status_code == 204

    rows = logs(db_session, "users", user_id)
    assert [row.action for row in rows] == ["CREATE", "UPDATE", "UPDATE", "UPDATE", "UPDATE"]
    assert all(row.user is not None and row.user.username == "audit_admin" for row in rows)
    assert rows[1].before_data == {"role": "viewer"}
    assert rows[1].after_data == {"role": "editor"}
    assert "パスワードを再設定" in str(rows[2].summary)
    assert "強制ログアウト" in str(rows[3].summary)
    assert rows[4].after_data == {"is_active": False}

    recorded = " ".join(f"{row.summary}{row.before_data}{row.after_data}" for row in rows)
    assert "First-password-1234" not in recorded
    assert NEW_PASSWORD not in recorded
    assert "argon2" not in recorded


def test_project_management_is_audited_and_survives_deletion(
    admin: TestClient, db_session: Session
) -> None:
    created = admin.post("/api/projects", json={"name": "監査対象"})
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    path = f"/api/projects/{project_id}"

    renamed = admin.patch(path, json={"version": created.json()["version"], "name": "改名後"})
    assert renamed.status_code == 200, renamed.text
    deleted = admin.delete(path, params={"version": renamed.json()["version"]})
    assert deleted.status_code == 204, deleted.text

    rows = logs(db_session, "projects", project_id)
    assert [row.action for row in rows] == ["CREATE", "UPDATE", "DELETE"]
    assert rows[1].before_data == {"name": "監査対象"}
    assert rows[1].after_data == {"name": "改名後"}
    assert "改名後" in str(rows[2].summary)


def test_dataset_settings_change_is_audited(admin: TestClient, db_session: Session) -> None:
    project = make_project(db_session, name="Dataset の監査")
    db_session.commit()
    created = admin.post("/api/datasets", json={"project_id": project.id, "name": "変更前"}).json()

    response = admin.patch(
        f"/api/datasets/{created['id']}",
        json={"version": created["version"], "name": "変更後"},
    )
    assert response.status_code == 200, response.text

    last = logs(db_session, "datasets", created["id"])[-1]
    assert last.action == "UPDATE"
    assert last.project_id == project.id
    assert last.before_data == {"name": "変更前"}
    assert last.after_data == {"name": "変更後"}


def test_gis_layer_settings_and_import_deletion_are_audited(
    admin: TestClient, db_session: Session
) -> None:
    project = make_project(db_session, name="GIS の監査")
    batch = GisImportBatch(
        layer_type="school",
        prefecture_code="16",
        source_filename="schools.zip",
        status="completed",
    )
    db_session.add(batch)
    db_session.commit()
    batch_id = batch.id

    path = f"/api/projects/{project.id}/gis-layers/school"
    for enabled in (True, False):
        response = admin.put(path, json={"enabled": enabled, "prefecture_codes": ["16"]})
        assert response.status_code == 200, response.text
    assert admin.delete(f"/api/gis-layers/imports/{batch_id}").status_code == 204

    settings = list(
        db_session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "project_gis_layers", AuditLog.project_id == project.id)
            .order_by(AuditLog.id)
        )
    )
    assert [row.action for row in settings] == ["CREATE", "UPDATE"]
    assert settings[1].before_data == {"enabled": True}
    assert settings[1].after_data == {"enabled": False}
    (removed,) = logs(db_session, "gis_import_batches", batch_id)
    assert removed.action == "DELETE"


def test_unchanged_update_is_not_audited(admin: TestClient, db_session: Session) -> None:
    created = admin.post("/api/projects", json={"name": "変更なし"}).json()
    response = admin.patch(
        f"/api/projects/{created['id']}",
        json={"version": created["version"], "description": None},
    )
    assert response.status_code == 200, response.text
    assert [row.action for row in logs(db_session, "projects", created["id"])] == ["CREATE"]


# =============================================================================
# 検出の仕組み
# =============================================================================
def test_missing_audit_record_fails_the_test(
    admin: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """記録を外すと、API を呼んだ時点で失敗する。"""
    target = make_user(db_session, username="unrecorded", role="viewer", is_system_admin=False)
    db_session.commit()
    assert user_service.audit_service is audit_service
    monkeypatch.setattr(audit_service, "record", lambda *_args, **_kwargs: None)

    with pytest.raises(AssertionError, match=r"PATCH /api/users/\{user_id\}"):
        admin.patch(f"/api/users/{target.id}", json={"version": target.version, "role": "editor"})


def test_not_audited_lists_only_existing_endpoints(db_app: FastAPI) -> None:
    assert set(NOT_AUDITED) <= {key for key, _ in _endpoints(db_app)}
