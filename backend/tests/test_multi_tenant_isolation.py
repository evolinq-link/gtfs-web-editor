"""複数事業者(マルチテナント)対応の統合テスト(設計書 E-11)。

`tests/test_project_scope.py` が `project_scope.py` を直接テストするのに対し、
ここでは実際の HTTP 経由で「事業者Aのユーザーは事業者Bを見られない・
触れない」という、今回のテーマそのものを確認する。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Dataset, DiffSet, Job, Project
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db


@pytest.fixture
def project_a(db_session: Session) -> Project:
    return make_project(db_session, name="事業者A")


@pytest.fixture
def project_b(db_session: Session) -> Project:
    return make_project(db_session, name="事業者B")


@pytest.fixture
def dataset_a(db_session: Session, project_a: Project) -> Dataset:
    item = Dataset(
        project_id=project_a.id, name="事業者A のデータ", source_type="upload", status="ready"
    )
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def dataset_b(db_session: Session, project_b: Project) -> Dataset:
    item = Dataset(
        project_id=project_b.id, name="事業者B のデータ", source_type="upload", status="ready"
    )
    db_session.add(item)
    db_session.flush()
    return item


def _member_client(
    db_client: TestClient,
    db_session: Session,
    *,
    username: str,
    project: Project,
    role: str,
) -> TestClient:
    """事業者Aの `role` メンバー(システム管理者ではない)としてログインする。"""
    user = make_user(db_session, username=username, is_system_admin=False)
    make_project_member(db_session, project=project, user=user, role=role)
    db_session.commit()
    login(db_client, username)
    return db_client


def test_editor_sees_own_project_dataset_but_not_the_other(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    dataset_a: Dataset,
    dataset_b: Dataset,
) -> None:
    """事業者Aの editor は A の Dataset は 200、B の Dataset は 404。"""
    client = _member_client(
        db_client, db_session, username="editor_a", project=project_a, role="editor"
    )

    own = client.get(f"/api/datasets/{dataset_a.id}")
    assert own.status_code == 200, own.text
    assert own.json()["name"] == dataset_a.name

    other = client.get(f"/api/datasets/{dataset_b.id}")
    assert other.status_code == 404, other.text


def test_editor_sees_own_project_but_not_the_other(
    db_client: TestClient, db_session: Session, project_a: Project, project_b: Project
) -> None:
    """事業者Aの editor は Project A は 200、Project B は 404。"""
    client = _member_client(
        db_client, db_session, username="editor_a_proj", project=project_a, role="editor"
    )

    own = client.get(f"/api/projects/{project_a.id}")
    assert own.status_code == 200, own.text

    other = client.get(f"/api/projects/{project_b.id}")
    assert other.status_code == 404, other.text


def test_editor_can_edit_own_dataset(
    db_client: TestClient, db_session: Session, project_a: Project, dataset_a: Dataset
) -> None:
    """事業者Aの editor は A の Dataset を編集できる(EDIT_GTFS が通る)。"""
    client = _member_client(
        db_client, db_session, username="editor_a_edit", project=project_a, role="editor"
    )

    response = client.put(f"/api/datasets/{dataset_a.id}/fares/flat", json={"price": 200})
    assert response.status_code == 200, response.text


def test_owner_can_create_dataset_in_own_project(
    db_client: TestClient, db_session: Session, project_a: Project
) -> None:
    """事業者Aの owner は A に Dataset を新規作成できる(MANAGE_DATASETS が通る)。

    `owner` は project_members だけの語彙で、グローバル role には存在しない
    （`app/models/project_member.py` 参照）。それでも
    `project_scope._PROJECT_ROLE_TO_GLOBAL_ROLE["owner"] == Role.ADMIN` 経由で
    `PROJECT_SCOPED_PERMISSIONS` を全て持つため、自分の Project 内では
    Dataset の器を作れる(要件5)。
    """
    client = _member_client(
        db_client, db_session, username="owner_a_create", project=project_a, role="owner"
    )

    response = client.post(
        "/api/datasets",
        json={"project_id": project_a.id, "name": "owner が作った Dataset"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["project"]["id"] == project_a.id


def test_editor_cannot_create_dataset_in_own_project(
    db_client: TestClient, db_session: Session, project_a: Project
) -> None:
    """`editor` は EDIT_GTFS は持つが MANAGE_DATASETS は持たない(器の作成不可)。"""
    client = _member_client(
        db_client, db_session, username="editor_a_create", project=project_a, role="editor"
    )

    response = client.post(
        "/api/datasets",
        json={"project_id": project_a.id, "name": "editor が作ろうとした Dataset"},
    )
    assert response.status_code == 403, response.text


def test_viewer_cannot_edit_own_dataset(
    db_client: TestClient, db_session: Session, project_a: Project, dataset_a: Dataset
) -> None:
    """事業者Aの viewer は所属していても EDIT_GTFS までは持たない(403)。"""
    client = _member_client(
        db_client, db_session, username="viewer_a_edit", project=project_a, role="viewer"
    )

    # 存在は見える(所属している)
    assert client.get(f"/api/datasets/{dataset_a.id}").status_code == 200

    response = client.put(f"/api/datasets/{dataset_a.id}/fares/flat", json={"price": 200})
    assert response.status_code == 403, response.text


def test_non_member_cannot_edit_or_see_dataset(
    db_client: TestClient, db_session: Session, dataset_a: Dataset
) -> None:
    """どの Project にも属さないユーザーは、存在自体を教えられない(404)。"""
    make_user(db_session, username="outsider_isolation", is_system_admin=False)
    db_session.commit()
    login(db_client, "outsider_isolation")

    get_response = db_client.get(f"/api/datasets/{dataset_a.id}")
    assert get_response.status_code == 404, get_response.text

    put_response = db_client.put(f"/api/datasets/{dataset_a.id}/fares/flat", json={"price": 200})
    assert put_response.status_code == 404, put_response.text


def test_list_datasets_does_not_leak_other_projects(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    dataset_a: Dataset,
    dataset_b: Dataset,
) -> None:
    """一覧 API は他事業者の Dataset を含まない(SQL レベルのフィルタ)。"""
    client = _member_client(
        db_client, db_session, username="editor_a_list", project=project_a, role="editor"
    )

    body = client.get("/api/datasets", params={"page_size": 100}).json()
    ids = {item["id"] for item in body["items"]}

    assert dataset_a.id in ids
    assert dataset_b.id not in ids


def test_list_projects_does_not_leak_other_projects(
    db_client: TestClient, db_session: Session, project_a: Project, project_b: Project
) -> None:
    """一覧 API は他事業者の Project を含まない(SQL レベルのフィルタ)。"""
    client = _member_client(
        db_client, db_session, username="editor_a_list_proj", project=project_a, role="editor"
    )

    body = client.get("/api/projects", params={"page_size": 100}).json()
    ids = {item["id"] for item in body["items"]}

    assert project_a.id in ids
    assert project_b.id not in ids


def test_system_admin_cannot_see_other_project_data_without_membership(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    project_b: Project,
    dataset_a: Dataset,
    dataset_b: Dataset,
) -> None:
    """システム管理者は Project の一覧・メタデータ・メンバー管理はできるが、
    メンバーでない Project のデータ本体（Dataset・監査ログ等）は見られない。"""
    admin = make_user(
        db_session,
        username="sysadmin_isolation",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    login(db_client, "sysadmin_isolation")

    assert db_client.get(f"/api/datasets/{dataset_a.id}").status_code == 404
    assert db_client.get(f"/api/datasets/{dataset_b.id}").status_code == 404
    assert db_client.get(f"/api/projects/{project_a.id}").status_code == 200
    assert db_client.get(f"/api/projects/{project_b.id}").status_code == 200
    assert db_client.get(f"/api/projects/{project_a.id}/audit-log").status_code == 403
    assert db_client.get(f"/api/projects/{project_a.id}/members").status_code == 200

    projects = db_client.get("/api/projects", params={"page_size": 100}).json()
    by_id = {item["id"]: item for item in projects["items"]}
    assert {project_a.id, project_b.id} <= set(by_id)
    assert not any(by_id[project_a.id]["permissions"].values())
    assert not any(by_id[project_b.id]["permissions"].values())

    datasets = db_client.get("/api/datasets", params={"page_size": 100}).json()
    assert {dataset_a.id, dataset_b.id}.isdisjoint({item["id"] for item in datasets["items"]})

    make_project_member(db_session, project=project_a, user=admin, role="owner")
    db_session.commit()
    assert db_client.get(f"/api/datasets/{dataset_a.id}").status_code == 200
    assert db_client.get(f"/api/datasets/{dataset_b.id}").status_code == 404
    assert db_client.get(f"/api/projects/{project_a.id}/audit-log").status_code == 200
    datasets = db_client.get("/api/datasets", params={"page_size": 100}).json()
    ids = {item["id"] for item in datasets["items"]}
    assert dataset_a.id in ids
    assert dataset_b.id not in ids


def test_system_admin_cannot_see_other_project_jobs_and_diffs_without_membership(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    project_b: Project,
    dataset_a: Dataset,
    dataset_b: Dataset,
) -> None:
    job_a = Job(type="EXPORT", status="queued", dataset_id=dataset_a.id, project_id=project_a.id)
    job_b = Job(type="EXPORT", status="queued", dataset_id=dataset_b.id, project_id=project_b.id)
    diff_a = DiffSet(name="diff a", source_dataset_id=dataset_a.id)
    diff_b = DiffSet(name="diff b", source_dataset_id=dataset_b.id)
    db_session.add_all([job_a, job_b, diff_a, diff_b])
    db_session.flush()

    admin = make_user(
        db_session,
        username="sysadmin_other_data",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    login(db_client, "sysadmin_other_data")

    assert db_client.get(f"/api/jobs/{job_a.id}").status_code == 404
    assert db_client.get(f"/api/jobs/{job_b.id}").status_code == 404
    assert db_client.post(f"/api/jobs/{job_a.id}/cancel").status_code == 404
    assert db_client.get(f"/api/diff-sets/{diff_a.id}").status_code == 404
    assert db_client.get(f"/api/diff-sets/{diff_b.id}").status_code == 404
    assert db_client.get(f"/api/diff-sets/{diff_a.id}/entries").status_code == 404
    assert db_client.get(f"/api/diff-sets/{diff_a.id}/export").status_code == 404
    assert db_client.delete(f"/api/diff-sets/{diff_a.id}").status_code == 404
    assert (
        db_client.post(f"/api/datasets/{dataset_a.id}/diff-sets/{diff_a.id}/dry-run").status_code
        == 404
    )

    job_ids = {
        item["id"] for item in db_client.get("/api/jobs", params={"page_size": 100}).json()["items"]
    }
    assert {job_a.id, job_b.id}.isdisjoint(job_ids)
    diff_ids = {item["id"] for item in db_client.get("/api/diff-sets").json()}
    assert {diff_a.id, diff_b.id}.isdisjoint(diff_ids)

    make_project_member(db_session, project=project_a, user=admin, role="owner")
    db_session.commit()
    assert db_client.get(f"/api/jobs/{job_a.id}").status_code == 200
    assert db_client.get(f"/api/jobs/{job_b.id}").status_code == 404
    assert db_client.get(f"/api/diff-sets/{diff_a.id}").status_code == 200
    assert db_client.get(f"/api/diff-sets/{diff_b.id}").status_code == 404


def test_system_admin_cannot_access_or_mutate_other_project_dataset_endpoints(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    dataset_a: Dataset,
) -> None:
    make_user(
        db_session,
        username="sysadmin_dataset_guard",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    login(db_client, "sysadmin_dataset_guard")

    dataset_id = dataset_a.id
    assert db_client.get(f"/api/datasets/{dataset_id}/summary").status_code == 404
    assert db_client.get(f"/api/datasets/{dataset_id}/files").status_code == 404
    assert (
        db_client.patch(
            f"/api/datasets/{dataset_id}",
            json={"version": dataset_a.version, "name": "changed"},
        ).status_code
        == 404
    )
    assert (
        db_client.delete(
            f"/api/datasets/{dataset_id}", params={"version": dataset_a.version}
        ).status_code
        == 404
    )
    create_response = db_client.post(
        "/api/datasets", json={"project_id": project_a.id, "name": "blocked"}
    )
    assert create_response.status_code == 403
    assert create_response.json()["error"]["details"]["required_permission"] == "manage_datasets"


def test_system_admin_non_member_can_manage_project_metadata(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
) -> None:
    make_user(
        db_session,
        username="sysadmin_project_manager",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    login(db_client, "sysadmin_project_manager")

    response = db_client.patch(
        f"/api/projects/{project_a.id}",
        json={"version": project_a.version, "description": "managed by system admin"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["description"] == "managed by system admin"
    assert response.json()["permissions"]["manage_datasets"] is False


# -----------------------------------------------------------------------------
# `permissions` フィールド(ProjectRead/DatasetRead)
#
# フロントの `usePermission()` はグローバルな role しか見ないため、システム
# 管理者ではない Project メンバーの実際の権限を反映できない。`GET
# /api/projects/{id}` と `GET /api/datasets/{id}` に載るこのフィールドが
# フロントの唯一の判断材料になるため、実際の HTTP 応答で検証する。
# -----------------------------------------------------------------------------
def test_project_response_carries_owner_permissions(
    db_client: TestClient, db_session: Session, project_a: Project
) -> None:
    client = _member_client(
        db_client, db_session, username="perm_owner_a", project=project_a, role="owner"
    )

    body = client.get(f"/api/projects/{project_a.id}").json()
    assert body["permissions"]["manage_datasets"] is True
    assert body["permissions"]["edit_gtfs"] is True


def test_project_response_carries_viewer_permissions(
    db_client: TestClient, db_session: Session, project_a: Project
) -> None:
    client = _member_client(
        db_client, db_session, username="perm_viewer_a", project=project_a, role="viewer"
    )

    body = client.get(f"/api/projects/{project_a.id}").json()
    assert body["permissions"]["manage_datasets"] is False
    assert body["permissions"]["edit_gtfs"] is False


def test_dataset_response_carries_editor_permissions_but_not_manage_datasets(
    db_client: TestClient, db_session: Session, project_a: Project, dataset_a: Dataset
) -> None:
    client = _member_client(
        db_client, db_session, username="perm_editor_a", project=project_a, role="editor"
    )

    body = client.get(f"/api/datasets/{dataset_a.id}").json()
    assert body["permissions"]["edit_gtfs"] is True
    assert body["permissions"]["manage_datasets"] is False


def test_list_projects_carries_per_row_permissions_across_different_roles(
    db_client: TestClient, db_session: Session, project_a: Project, project_b: Project
) -> None:
    """同じユーザーが Project ごとに違う役割を持つとき、一覧の行ごとに反映される。"""
    user = make_user(db_session, username="perm_multi_role", is_system_admin=False)
    make_project_member(db_session, project=project_a, user=user, role="owner")
    make_project_member(db_session, project=project_b, user=user, role="viewer")
    db_session.commit()
    login(db_client, "perm_multi_role")

    body = db_client.get("/api/projects", params={"page_size": 100}).json()
    by_id = {item["id"]: item for item in body["items"]}

    assert by_id[project_a.id]["permissions"]["manage_datasets"] is True
    assert by_id[project_b.id]["permissions"]["manage_datasets"] is False


def test_list_datasets_carries_per_row_permissions(
    db_client: TestClient,
    db_session: Session,
    project_a: Project,
    project_b: Project,
    dataset_a: Dataset,
) -> None:
    dataset_a2 = Dataset(
        project_id=project_b.id, name="事業者B のデータ2", source_type="upload", status="ready"
    )
    db_session.add(dataset_a2)
    db_session.flush()

    user = make_user(db_session, username="perm_multi_role_ds", is_system_admin=False)
    make_project_member(db_session, project=project_a, user=user, role="owner")
    make_project_member(db_session, project=project_b, user=user, role="viewer")
    db_session.commit()
    login(db_client, "perm_multi_role_ds")

    body = db_client.get("/api/datasets", params={"page_size": 100}).json()
    by_id = {item["id"]: item for item in body["items"]}

    assert by_id[dataset_a.id]["permissions"]["manage_datasets"] is True
    assert by_id[dataset_a2.id]["permissions"]["manage_datasets"] is False
