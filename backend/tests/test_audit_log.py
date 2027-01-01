"""監査ログ閲覧 API のテスト（要件26 / 設計書 E-7・E-11 / レビュー指摘⑥）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Dataset, Project
from app.services import audit_service
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    return make_project(db_session, name="audit-log テスト")


@pytest.fixture
def other_project(db_session: Session) -> Project:
    return make_project(db_session, name="audit-log テスト（他事業者）")


@pytest.fixture
def dataset(db_session: Session, project: Project) -> Dataset:
    item = Dataset(project_id=project.id, name="audit-log 用", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def other_dataset(db_session: Session, project: Project) -> Dataset:
    item = Dataset(
        project_id=project.id,
        name="audit-log 用（別 Dataset）",
        source_type="upload",
        status="ready",
    )
    db_session.add(item)
    db_session.flush()
    return item


def _seed_logs(
    db_session: Session, *, project: Project, dataset: Dataset, other_dataset: Dataset
) -> None:
    audit_service.record(db_session, action="CREATE", dataset=dataset, summary="dataset 向けログ")
    audit_service.record(
        db_session, action="UPDATE", dataset=other_dataset, summary="other_dataset 向けログ"
    )
    audit_service.record(
        db_session, action="CREATE", project_id=project.id, summary="project 直下のログ"
    )
    db_session.commit()


def test_admin_sees_project_scoped_audit_log(
    db_client: TestClient,
    db_session: Session,
    project: Project,
    dataset: Dataset,
    other_dataset: Dataset,
    other_project: Project,
) -> None:
    _seed_logs(db_session, project=project, dataset=dataset, other_dataset=other_dataset)
    audit_service.record(
        db_session, action="CREATE", project_id=other_project.id, summary="他事業者"
    )
    db_session.commit()

    admin = make_user(db_session, username="audit_admin", role="admin", is_system_admin=True)
    make_project_member(db_session, project=project, user=admin, role="owner")
    db_session.commit()
    login(db_client, "audit_admin")

    response = db_client.get(f"/api/projects/{project.id}/audit-log")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    summaries = {item["summary"] for item in body["items"]}
    assert "他事業者" not in summaries


def test_dataset_id_filter_narrows_to_one_dataset(
    db_client: TestClient,
    db_session: Session,
    project: Project,
    dataset: Dataset,
    other_dataset: Dataset,
) -> None:
    _seed_logs(db_session, project=project, dataset=dataset, other_dataset=other_dataset)

    admin = make_user(db_session, username="audit_admin_ds", role="admin", is_system_admin=True)
    make_project_member(db_session, project=project, user=admin, role="owner")
    db_session.commit()
    login(db_client, "audit_admin_ds")

    response = db_client.get(
        f"/api/projects/{project.id}/audit-log", params={"dataset_id": dataset.id}
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["dataset_id"] == dataset.id


def test_viewer_and_editor_cannot_view_audit_log(
    db_client: TestClient, db_session: Session, project: Project
) -> None:
    """VIEW_AUDIT はグローバル admin にしか無い。"""
    for role in ("viewer", "editor"):
        username = f"audit_{role}"
        user = make_user(db_session, username=username, role=role, is_system_admin=False)
        make_project_member(db_session, project=project, user=user, role=role)
        db_session.commit()
        login(db_client, username)

        response = db_client.get(f"/api/projects/{project.id}/audit-log")
        assert response.status_code == 403, response.text


def test_non_member_cannot_view_audit_log(
    db_client: TestClient, db_session: Session, project: Project
) -> None:
    make_user(db_session, username="audit_outsider", is_system_admin=False)
    db_session.commit()
    login(db_client, "audit_outsider")

    response = db_client.get(f"/api/projects/{project.id}/audit-log")
    assert response.status_code == 404, response.text
