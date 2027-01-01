"""料金プラン(free/basic)による機能制限の統合テスト。

`tests/test_plan_features.py` が `plan_features.py` を直接テストするのに
対し、ここでは実際の HTTP 経由での挙動を確認する。時刻表(バス停時刻表・
マイ時刻表)・経路探索/Shape 候補生成は、いずれも free でも使える一般機能に
なったため、ここでは「プランに関わらず通る」ことだけを確認する。GIS分析
レイヤ配信(`gis-layers/.../features`)は引き続き basic プラン限定なので、
これが「free では役割に関わらず 403、システム管理者は bypass する」ことを
確認する側になる。役割(owner/editor/viewer)の軸は `tests/test_
permissions.py` / `tests/test_multi_tenant_isolation.py` が担うので、
ここでは常に十分な役割(editor)を与えたうえで、プランだけを変えて挙動を見る。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Dataset, Project
from tests.conftest import requires_db
from tests.factories import login, make_project, make_project_member, make_user

pytestmark = requires_db

DUMMY_PK = 999999


@pytest.fixture
def free_project(db_session: Session) -> Project:
    return make_project(db_session, name="plan_gating free", plan="free")


@pytest.fixture
def basic_project(db_session: Session) -> Project:
    return make_project(db_session, name="plan_gating basic", plan="basic")


def _dataset_for(db_session: Session, project: Project, name: str) -> Dataset:
    item = Dataset(project_id=project.id, name=name, source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()
    return item


def _editor_client(
    db_client: TestClient, db_session: Session, *, username: str, project: Project
) -> TestClient:
    """役割は十分(editor)だが、システム管理者ではないユーザーとしてログインする。"""
    user = make_user(db_session, username=username, is_system_admin=False)
    make_project_member(db_session, project=project, user=user, role="editor")
    db_session.commit()
    login(db_client, username)
    return db_client


# -----------------------------------------------------------------------------
# 時刻表(住民向け2画面) — free でも使える一般機能なので、プランでは止まらない
# -----------------------------------------------------------------------------
def test_timetable_allowed_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "timetable free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_timetable_free", project=free_project
    )

    response = client.get(f"/api/datasets/{dataset.id}/stops/{DUMMY_PK}/timetable")
    # 存在しない停留所なので 404 等にはなりうるが、プランでは止まらない
    assert response.status_code != 403, response.text


def test_timetable_allowed_on_basic_plan(
    db_client: TestClient, db_session: Session, basic_project: Project
) -> None:
    dataset = _dataset_for(db_session, basic_project, "timetable basic dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_timetable_basic", project=basic_project
    )

    response = client.get(f"/api/datasets/{dataset.id}/stops/{DUMMY_PK}/timetable")
    assert response.status_code != 403, response.text


def test_my_timetable_pdf_allowed_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "my-timetable free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_my_timetable_free", project=free_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/my-timetable/pdf",
        json={"title": "test", "items": []},
    )
    assert response.status_code != 403, response.text


# -----------------------------------------------------------------------------
# 経路探索 / Shape 候補生成 — free でも使える一般機能なので、プランでは止まらない
# -----------------------------------------------------------------------------
def test_routing_route_allowed_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "routing free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_route_free", project=free_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/routing/route",
        json={
            "waypoints": [{"lat": 36.7, "lon": 137.2}, {"lat": 36.71, "lon": 137.21}],
            "costing": "bus",
            "simplify_tolerance_m": None,
        },
    )
    # テスト環境では経路探索エンジンが未構成のことがあり 409 になりうるが、
    # プランでは止まらない
    assert response.status_code != 403, response.text


def test_routing_route_allowed_on_basic_plan(
    db_client: TestClient, db_session: Session, basic_project: Project
) -> None:
    dataset = _dataset_for(db_session, basic_project, "routing basic dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_route_basic", project=basic_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/routing/route",
        json={
            "waypoints": [{"lat": 36.7, "lon": 137.2}, {"lat": 36.71, "lon": 137.21}],
            "costing": "bus",
            "simplify_tolerance_m": None,
        },
    )
    # テスト環境では経路探索エンジンが未構成のことがあり 409 になりうるが、
    # プランでは止まらない
    assert response.status_code != 403, response.text


def test_routing_match_allowed_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "match free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_match_free", project=free_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/routing/match",
        json={
            "points": [{"lat": 36.7, "lon": 137.2}],
            "costing": "bus",
            "simplify_tolerance_m": None,
        },
    )
    assert response.status_code != 403, response.text


def test_shape_candidate_allowed_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "shape-candidate free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_shape_candidate_free", project=free_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/trips/{DUMMY_PK}/shape-candidate",
        json={
            "costing": "bus",
            "from_stop_sequence": None,
            "to_stop_sequence": None,
            "simplify_tolerance_m": None,
        },
    )
    assert response.status_code != 403, response.text


def test_shape_candidate_allowed_on_basic_plan(
    db_client: TestClient, db_session: Session, basic_project: Project
) -> None:
    dataset = _dataset_for(db_session, basic_project, "shape-candidate basic dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_shape_candidate_basic", project=basic_project
    )

    response = client.post(
        f"/api/datasets/{dataset.id}/trips/{DUMMY_PK}/shape-candidate",
        json={
            "costing": "bus",
            "from_stop_sequence": None,
            "to_stop_sequence": None,
            "simplify_tolerance_m": None,
        },
    )
    assert response.status_code != 403, response.text


# -----------------------------------------------------------------------------
# GIS分析レイヤ配信 — 引き続き basic プラン限定(free では役割に関わらず 403)
# -----------------------------------------------------------------------------
def test_gis_layer_features_blocked_on_free_plan(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    dataset = _dataset_for(db_session, free_project, "gis-layer free dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_gis_free", project=free_project
    )

    response = client.get(f"/api/datasets/{dataset.id}/gis-layers/school/features")
    assert response.status_code == 403, response.text
    assert response.json()["error"]["details"]["required_plan_feature"] == "gis_analysis"


def test_gis_layer_features_allowed_on_basic_plan(
    db_client: TestClient, db_session: Session, basic_project: Project
) -> None:
    dataset = _dataset_for(db_session, basic_project, "gis-layer basic dataset")
    client = _editor_client(
        db_client, db_session, username="plan_gate_gis_basic", project=basic_project
    )

    response = client.get(f"/api/datasets/{dataset.id}/gis-layers/school/features")
    assert response.status_code != 403, response.text


# -----------------------------------------------------------------------------
# システム管理者はプランに関わらず全事業者で使える(移行で締め出さない)
# -----------------------------------------------------------------------------
def test_system_admin_bypasses_free_plan_restriction(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    """経路探索は free でも通るようになったため、実際にまだ制限が残る
    GIS分析(`gis_analysis`)で確認する。"""
    dataset = _dataset_for(db_session, free_project, "sysadmin free dataset")
    admin = make_user(db_session, username="plan_gate_sysadmin", role="admin", is_system_admin=True)
    make_project_member(db_session, project=free_project, user=admin, role="owner")
    db_session.commit()
    login(db_client, "plan_gate_sysadmin")

    response = db_client.get(f"/api/datasets/{dataset.id}/gis-layers/school/features")
    assert response.status_code != 403, response.text


# -----------------------------------------------------------------------------
# `permissions` フィールド(ProjectRead/DatasetRead)の `plan_features`
# -----------------------------------------------------------------------------
def test_project_response_carries_plan_and_plan_features(
    db_client: TestClient, db_session: Session, free_project: Project
) -> None:
    client = _editor_client(
        db_client, db_session, username="plan_gate_project_read", project=free_project
    )

    body = client.get(f"/api/projects/{free_project.id}").json()
    assert body["plan"] == "free"
    assert body["plan_features"] == {"route_shape": True, "gis_analysis": False}


def test_dataset_response_carries_plan_features(
    db_client: TestClient, db_session: Session, basic_project: Project
) -> None:
    dataset = _dataset_for(db_session, basic_project, "dataset read plan_features")
    client = _editor_client(
        db_client, db_session, username="plan_gate_dataset_read", project=basic_project
    )

    body = client.get(f"/api/datasets/{dataset.id}").json()
    assert body["plan_features"] == {"route_shape": True, "gis_analysis": True}
