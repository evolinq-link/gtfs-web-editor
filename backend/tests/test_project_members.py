"""Project メンバー管理 API のテスト（複数事業者対応 / 設計書 E-11）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    return make_project(db_session, name="member テスト")


@pytest.fixture
def member_user(db_session: Session) -> User:
    return make_user(db_session, username="member_target", is_system_admin=False)


@pytest.fixture
def sysadmin_client(db_client: TestClient, db_session: Session) -> TestClient:
    make_user(db_session, username="member_admin", role="admin", is_system_admin=True)
    db_session.commit()
    login(db_client, "member_admin")
    return db_client


def test_add_list_and_remove_member(
    sysadmin_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    add_response = sysadmin_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": member_user.id, "role": "editor"},
    )
    assert add_response.status_code == 201, add_response.text
    body = add_response.json()
    assert body["role"] == "editor"
    assert body["user"]["id"] == member_user.id
    assert body["user"]["username"] == member_user.username
    member_id = body["id"]

    list_response = sysadmin_client.get(f"/api/projects/{project.id}/members")
    assert list_response.status_code == 200, list_response.text
    ids = {item["id"] for item in list_response.json()}
    assert member_id in ids

    delete_response = sysadmin_client.delete(f"/api/projects/{project.id}/members/{member_id}")
    assert delete_response.status_code == 204, delete_response.text

    list_after = sysadmin_client.get(f"/api/projects/{project.id}/members")
    assert member_id not in {item["id"] for item in list_after.json()}


def test_add_member_duplicate_is_conflict(
    sysadmin_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    make_project_member(db_session, project=project, user=member_user, role="viewer")
    db_session.commit()

    response = sysadmin_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": member_user.id, "role": "editor"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "DUPLICATE_PROJECT_MEMBER"


def test_add_member_unknown_user_is_not_found(
    sysadmin_client: TestClient, project: Project
) -> None:
    response = sysadmin_client.post(
        f"/api/projects/{project.id}/members", json={"user_id": 999999, "role": "viewer"}
    )
    assert response.status_code == 404, response.text


def test_add_member_invalid_role_is_rejected(
    sysadmin_client: TestClient, member_user: User, project: Project
) -> None:
    response = sysadmin_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": member_user.id, "role": "admin"},
    )
    assert response.status_code == 422, response.text


def test_update_member_role(
    sysadmin_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    member = make_project_member(db_session, project=project, user=member_user, role="viewer")
    db_session.commit()

    response = sysadmin_client.patch(
        f"/api/projects/{project.id}/members/{member.id}",
        json={"version": member.version, "role": "editor"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "editor"


def test_update_member_role_version_conflict(
    sysadmin_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    member = make_project_member(db_session, project=project, user=member_user, role="viewer")
    db_session.commit()

    response = sysadmin_client.patch(
        f"/api/projects/{project.id}/members/{member.id}",
        json={"version": member.version + 1, "role": "editor"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_update_member_role_not_found(sysadmin_client: TestClient, project: Project) -> None:
    response = sysadmin_client.patch(
        f"/api/projects/{project.id}/members/999999",
        json={"version": 1, "role": "editor"},
    )
    assert response.status_code == 404, response.text


def test_remove_member_not_found(sysadmin_client: TestClient, project: Project) -> None:
    response = sysadmin_client.delete(f"/api/projects/{project.id}/members/999999")
    assert response.status_code == 404, response.text


def test_system_admin_non_member_can_manage_members(
    db_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    """メンバー管理はデータ閲覧とは別で、プロジェクト未所属のシステム管理者も行える。"""
    admin = make_user(
        db_session,
        username="member_nonmember_admin",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    login(db_client, "member_nonmember_admin")

    assert db_client.get(f"/api/projects/{project.id}/members").status_code == 200
    add_response = db_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": member_user.id, "role": "viewer"},
    )
    assert add_response.status_code == 201, add_response.text
    member_id = add_response.json()["id"]
    member_version = add_response.json()["version"]

    update_response = db_client.patch(
        f"/api/projects/{project.id}/members/{member_id}",
        json={"version": member_version, "role": "editor"},
    )
    assert update_response.status_code == 200, update_response.text
    assert update_response.json()["role"] == "editor"

    delete_response = db_client.delete(f"/api/projects/{project.id}/members/{member_id}")
    assert delete_response.status_code == 204, delete_response.text

    # 管理操作のあとでも、データ本体へのアクセス権は付与されない
    assert admin.is_system_admin is True
    assert db_client.get(f"/api/projects/{project.id}/audit-log").status_code == 403


def test_non_system_admin_cannot_manage_members(
    db_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    """Project 内 owner であっても v1 ではメンバー管理はシステム管理者限定。"""
    owner = make_user(db_session, username="member_owner", is_system_admin=False)
    make_project_member(db_session, project=project, user=owner, role="owner")
    db_session.commit()
    login(db_client, "member_owner")

    response = db_client.get(f"/api/projects/{project.id}/members")
    assert response.status_code == 403, response.text


def test_member_mutations_are_recorded_in_audit_log(
    sysadmin_client: TestClient, db_session: Session, project: Project, member_user: User
) -> None:
    add_response = sysadmin_client.post(
        f"/api/projects/{project.id}/members",
        json={"user_id": member_user.id, "role": "editor"},
    )
    assert add_response.status_code == 201, add_response.text

    audit_response = sysadmin_client.get(f"/api/projects/{project.id}/audit-log")
    assert audit_response.status_code == 200, audit_response.text
    actions = {item["action"] for item in audit_response.json()["items"]}
    assert "CREATE" in actions


def test_membership_scoped_to_its_own_project(db_session: Session) -> None:
    """DB レベルの確認: Project A のメンバーは Project B の members テーブルには現れない。"""
    project_a = make_project(db_session, name="member テスト A")
    project_b = make_project(db_session, name="member テスト B")
    user = make_user(db_session, username="member_scoped", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project_a, user=user, role="owner")
    db_session.commit()

    from app.repositories import project_member_repository

    assert len(project_member_repository.list_by_project(db_session, project_a.id)) == 1
    assert project_member_repository.list_by_project(db_session, project_b.id) == []
    assert isinstance(
        project_member_repository.get_by_project_and_user(
            db_session, project_id=project_a.id, user_id=user.id
        ),
        ProjectMember,
    )
