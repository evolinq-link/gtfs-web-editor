"""Project API のテスト。楽観的ロックと参照整合性を含む。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.dataset import Dataset
from app.models.project import Project
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db


def _login_as(client: TestClient, session: Session, role: str) -> None:
    make_user(session, username=f"user_{role}", role=role)
    session.commit()
    login(client, f"user_{role}")


def _login_as_project_member(
    client: TestClient, session: Session, *, project: Project, role: str, username: str
) -> None:
    """役割は project 内のみ（システム管理者ではない）でログインする。"""
    user = make_user(session, username=username, is_system_admin=False)
    make_project_member(session, project=project, user=user, role=role)
    session.commit()
    login(client, username)


def test_viewer_can_list_projects(db_client: TestClient, db_session: Session) -> None:
    make_project(db_session, name="事業者A")
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "事業者A"
    assert body["has_more"] is False


def test_viewer_cannot_create_project(db_client: TestClient, db_session: Session) -> None:
    """要件4 の権限表: Project 作成は admin のみ。"""
    _login_as(db_client, db_session, "viewer")

    response = db_client.post("/api/projects", json={"name": "新規"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert response.json()["error"]["details"]["required_permission"] == "manage_projects"


def test_editor_cannot_create_project(db_client: TestClient, db_session: Session) -> None:
    _login_as(db_client, db_session, "editor")

    response = db_client.post("/api/projects", json={"name": "新規"})

    assert response.status_code == 403


def test_admin_can_create_project(db_client: TestClient, db_session: Session) -> None:
    _login_as(db_client, db_session, "admin")

    response = db_client.post("/api/projects", json={"name": "事業者A", "description": "説明"})

    assert response.status_code == 201
    assert response.headers["Location"].startswith("/api/projects/")
    body = response.json()
    assert body["name"] == "事業者A"
    assert body["version"] == 1
    assert body["created_by"]["username"] == "user_admin"
    assert body["permissions"]["manage_datasets"] is True


def test_duplicate_project_name_returns_409(db_client: TestClient, db_session: Session) -> None:
    make_project(db_session, name="事業者A")
    _login_as(db_client, db_session, "admin")

    response = db_client.post("/api/projects", json={"name": "事業者A"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_PROJECT_NAME"


def test_duplicate_name_is_case_insensitive(db_client: TestClient, db_session: Session) -> None:
    make_project(db_session, name="Operator A")
    _login_as(db_client, db_session, "admin")

    response = db_client.post("/api/projects", json={"name": "operator a"})

    assert response.status_code == 409


def test_update_requires_matching_version(db_client: TestClient, db_session: Session) -> None:
    """楽観的ロック（API 設計 1-7 / 要件34）。"""
    project = make_project(db_session, name="事業者A")
    project_id = project.id
    _login_as(db_client, db_session, "admin")

    stale_version = 1
    ok = db_client.patch(
        f"/api/projects/{project_id}",
        json={"version": stale_version, "description": "1 回目"},
    )
    assert ok.status_code == 200
    assert ok.json()["version"] == 2

    # 同じ version をもう一度送る = 表示後に他者が変更した状況
    conflict = db_client.patch(
        f"/api/projects/{project_id}",
        json={"version": stale_version, "description": "2 回目"},
    )

    assert conflict.status_code == 409
    error = conflict.json()["error"]
    assert error["code"] == "VERSION_CONFLICT"
    # 現在値を details.current に含む契約
    assert error["details"]["current_version"] == 2
    assert error["details"]["current"]["description"] == "1 回目"


def test_update_without_version_is_422(db_client: TestClient, db_session: Session) -> None:
    project = make_project(db_session, name="事業者A")
    _login_as(db_client, db_session, "admin")

    response = db_client.patch(f"/api/projects/{project.id}", json={"description": "x"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_project_editor_can_rename_project(db_client: TestClient, db_session: Session) -> None:
    """名前・説明の変更は edit_gtfs（project editor 以上）で足りる。"""
    project = make_project(db_session, name="事業者A")
    _login_as_project_member(
        db_client, db_session, project=project, role="editor", username="proj_editor"
    )

    response = db_client.patch(
        f"/api/projects/{project.id}",
        json={"version": 1, "name": "事業者A改", "description": "新しい説明"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "事業者A改"


def test_project_editor_cannot_change_plan(db_client: TestClient, db_session: Session) -> None:
    """プラン変更は課金に関わるため、project editor では不可（manage_projects が必要）。"""
    project = make_project(db_session, name="事業者A", plan="free")
    _login_as_project_member(
        db_client, db_session, project=project, role="editor", username="proj_editor"
    )

    response = db_client.patch(
        f"/api/projects/{project.id}",
        json={"version": 1, "plan": "basic"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["details"]["required_permission"] == "manage_projects"


def test_project_viewer_cannot_rename_project(db_client: TestClient, db_session: Session) -> None:
    project = make_project(db_session, name="事業者A")
    _login_as_project_member(
        db_client, db_session, project=project, role="viewer", username="proj_viewer"
    )

    response = db_client.patch(
        f"/api/projects/{project.id}",
        json={"version": 1, "name": "事業者A改"},
    )

    assert response.status_code == 403


def test_delete_requires_version(db_client: TestClient, db_session: Session) -> None:
    project = make_project(db_session, name="事業者A")
    _login_as(db_client, db_session, "admin")

    without = db_client.delete(f"/api/projects/{project.id}")
    assert without.status_code == 422

    ok = db_client.delete(f"/api/projects/{project.id}?version=1")
    assert ok.status_code == 204


def test_delete_with_stale_version_is_409(db_client: TestClient, db_session: Session) -> None:
    project = make_project(db_session, name="事業者A")
    _login_as(db_client, db_session, "admin")

    db_client.patch(f"/api/projects/{project.id}", json={"version": 1, "description": "x"})
    response = db_client.delete(f"/api/projects/{project.id}?version=1")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_delete_with_datasets_tells_to_delete_them_first(
    db_client: TestClient, db_session: Session
) -> None:
    """Dataset が残る Project は消せない。案内は「先に Dataset を削除」だけにする。

    以前は「別の Project へ移してください」とも案内していたが、移す手段は無い。
    """
    project = make_project(db_session, name="事業者A")
    db_session.add(Dataset(project_id=project.id, name="残っている版", source_type="upload"))
    db_session.commit()
    _login_as(db_client, db_session, "admin")

    response = db_client.delete(f"/api/projects/{project.id}?version=1")

    assert response.status_code == 409
    message = response.json()["error"]["message"]
    assert "Dataset をすべて削除" in message
    assert "移して" not in message


def test_get_missing_project_is_404(db_client: TestClient, db_session: Session) -> None:
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_invalid_sort_field_is_rejected(db_client: TestClient, db_session: Session) -> None:
    """ソート列はホワイトリスト（API 設計 1-6）。

    任意の文字列を ORDER BY に渡す実装なら SQL Injection の入口になる。
    """
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects?sort=password_hash")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_SORT_FIELD"


def test_sort_descending_is_supported(db_client: TestClient, db_session: Session) -> None:
    make_project(db_session, name="A社")
    make_project(db_session, name="B社")
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects?sort=-name")

    names = [item["name"] for item in response.json()["items"]]
    assert names == ["B社", "A社"]


def test_page_size_is_capped(db_client: TestClient, db_session: Session) -> None:
    """上限 200（API 設計 14章）。超える指定は 422。"""
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects?page_size=1000")

    assert response.status_code == 422


def test_pagination_reports_has_more(db_client: TestClient, db_session: Session) -> None:
    for index in range(5):
        make_project(db_session, name=f"P{index}")
    _login_as(db_client, db_session, "viewer")

    first = db_client.get("/api/projects?page=1&page_size=2").json()
    last = db_client.get("/api/projects?page=3&page_size=2").json()

    assert len(first["items"]) == 2
    assert first["has_more"] is True
    assert first["total"] == 5
    assert last["has_more"] is False


def test_keyword_search(db_client: TestClient, db_session: Session) -> None:
    make_project(db_session, name="市営バス", description="路線バス")
    make_project(db_session, name="観光バス", description="貸切")
    _login_as(db_client, db_session, "viewer")

    response = db_client.get("/api/projects?q=市営")

    assert response.json()["total"] == 1
    assert response.json()["items"][0]["name"] == "市営バス"


def test_unauthenticated_access_is_401(db_client: TestClient) -> None:
    response = db_client.get("/api/projects")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
