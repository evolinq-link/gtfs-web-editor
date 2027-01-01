"""GIS分析レイヤ API のテスト(管理者取り込み・Project設定・地図配信)。

役割(admin 専用の取り込み / editor 以上の Project設定)とプラン
(`PlanFeature.GIS_ANALYSIS`)は独立の軸であり、それぞれ
`tests/test_permissions.py` / `tests/test_plan_gating.py` が網羅的に検証する。
ここでは各エンドポイントの入出力そのもの(受理・拒否・GeoJSON の内容)を
確認する。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models import Dataset, Job, Project
from app.models.gis_layer import GisFeature, GisImportBatch, ProjectGisLayer
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gis_helpers import shapefile_zip_bytes

pytestmark = requires_db


@pytest.fixture(autouse=True)
def no_celery(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """`tests/test_import_api.py::no_celery` と同じ理由(Redis 不要にする)。"""
    enqueued: list[int] = []

    from app.services import job_service

    def fake_enqueue_job(session: object, job: Job, task: object, **_: object) -> None:
        enqueued.append(job.id)

    monkeypatch.setattr(job_service, "enqueue_job", fake_enqueue_job)
    return enqueued


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="GISレイヤ API", plan="basic")
    db_session.add(item)
    db_session.flush()
    db_session.commit()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project) -> Dataset:
    item = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()
    db_session.commit()
    return item


@pytest.fixture
def admin_client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="gis_api_admin", role="admin")
    return db_client


@pytest.fixture
def editor_client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="gis_api_editor", role="editor")
    return db_client


# =============================================================================
# 管理者向け: 取り込み
# =============================================================================
def test_create_import_accepts_zip_and_returns_202(
    admin_client: TestClient, db_session: Session, no_celery: list[int]
) -> None:
    content = shapefile_zip_bytes(geometry_kind="point")

    response = admin_client.post(
        "/api/gis-layers/imports/upload",
        files={"file": ("school.zip", content, "application/zip")},
        data={"layer_type": "school", "prefecture_code": "13"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["type"] == "IMPORT_GIS_LAYER"
    assert body["status"] == "queued"
    assert no_celery == [body["job_id"]]

    job = db_session.get(Job, body["job_id"])
    assert job is not None
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None
    assert batch.layer_type == "school"
    assert batch.prefecture_code == "13"
    assert batch.status == "processing"


def test_create_import_rejects_non_zip(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/gis-layers/imports/upload",
        files={"file": ("school.zip", b"not a zip", "application/zip")},
        data={"layer_type": "school", "prefecture_code": "13"},
    )
    assert response.status_code == 415, response.text


def test_create_import_rejects_invalid_layer_type(admin_client: TestClient) -> None:
    content = shapefile_zip_bytes(geometry_kind="point")
    response = admin_client.post(
        "/api/gis-layers/imports/upload",
        files={"file": ("x.zip", content, "application/zip")},
        data={"layer_type": "not_a_layer", "prefecture_code": "13"},
    )
    assert response.status_code == 422, response.text


def test_list_and_get_and_delete_import(
    admin_client: TestClient, db_session: Session, no_celery: list[int]
) -> None:
    content = shapefile_zip_bytes(geometry_kind="point")
    create = admin_client.post(
        "/api/gis-layers/imports/upload",
        files={"file": ("school.zip", content, "application/zip")},
        data={"layer_type": "school", "prefecture_code": "13"},
    )
    job_id = create.json()["job_id"]
    job = db_session.get(Job, job_id)
    assert job is not None
    batch_id = job.params["batch_id"]

    listing = admin_client.get("/api/gis-layers/imports")
    assert listing.status_code == 200, listing.text
    assert any(item["id"] == batch_id for item in listing.json()["items"])

    detail = admin_client.get(f"/api/gis-layers/imports/{batch_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "processing"

    deleted = admin_client.delete(f"/api/gis-layers/imports/{batch_id}")
    assert deleted.status_code == 204, deleted.text
    assert admin_client.get(f"/api/gis-layers/imports/{batch_id}").status_code == 404


# =============================================================================
# 管理者向け: 不動産情報ライブラリからの自動取得
# =============================================================================
def test_create_fetch_accepts_and_returns_202(
    admin_client: TestClient,
    db_session: Session,
    no_celery: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("REINFOLIB_API_KEY", "test-key")
    get_settings.cache_clear()

    response = admin_client.post(
        "/api/gis-layers/imports/fetch",
        json={"layer_type": "school", "prefecture_code": "13"},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["type"] == "IMPORT_GIS_LAYER"
    assert no_celery == [body["job_id"]]

    job = db_session.get(Job, body["job_id"])
    assert job is not None
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None
    assert batch.source == "api"

    get_settings.cache_clear()


def test_create_fetch_rejects_unsupported_layer_type(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/gis-layers/imports/fetch",
        json={"layer_type": "elevation_slope_mesh", "prefecture_code": "13"},
    )
    assert response.status_code == 422, response.text


def test_create_fetch_rejects_when_not_configured(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("REINFOLIB_API_KEY", "")
    get_settings.cache_clear()

    response = admin_client.post(
        "/api/gis-layers/imports/fetch",
        json={"layer_type": "school", "prefecture_code": "13"},
    )
    assert response.status_code == 409, response.text

    get_settings.cache_clear()


# =============================================================================
# Project 単位の表示設定
# =============================================================================
def test_get_gis_layers_defaults_all_disabled(editor_client: TestClient, project: Project) -> None:
    response = editor_client.get(f"/api/projects/{project.id}/gis-layers")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 7
    assert all(item["enabled"] is False for item in body)
    assert all(item["prefecture_codes"] == [] for item in body)


def test_update_gis_layer_persists_config(editor_client: TestClient, project: Project) -> None:
    response = editor_client.put(
        f"/api/projects/{project.id}/gis-layers/school",
        json={"enabled": True, "prefecture_codes": ["13", "14"], "bbox": None},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["prefecture_codes"] == ["13", "14"]

    refetched = editor_client.get(f"/api/projects/{project.id}/gis-layers")
    school = next(item for item in refetched.json() if item["layer_type"] == "school")
    assert school["enabled"] is True
    assert school["prefecture_codes"] == ["13", "14"]


def test_update_gis_layer_rejects_invalid_prefecture_code(
    editor_client: TestClient, project: Project
) -> None:
    response = editor_client.put(
        f"/api/projects/{project.id}/gis-layers/school",
        json={"enabled": True, "prefecture_codes": ["99"], "bbox": None},
    )
    assert response.status_code == 422, response.text


def test_update_gis_layer_rejects_invalid_bbox(editor_client: TestClient, project: Project) -> None:
    response = editor_client.put(
        f"/api/projects/{project.id}/gis-layers/population_mesh",
        json={
            "enabled": True,
            "prefecture_codes": [],
            "bbox": {"min_lon": 140, "min_lat": 35, "max_lon": 139, "max_lat": 36},
        },
    )
    assert response.status_code == 422, response.text


# =============================================================================
# 地図への配信
# =============================================================================
def _seed_feature(
    db_session: Session, *, layer_type: str, prefecture_code: str, lon: float, lat: float, name: str
) -> None:
    batch = GisImportBatch(
        layer_type=layer_type,
        prefecture_code=prefecture_code,
        source_filename="seed.zip",
        status="completed",
        row_count=1,
    )
    db_session.add(batch)
    db_session.flush()
    db_session.execute(
        insert(GisFeature),
        [
            {
                "layer_type": layer_type,
                "prefecture_code": prefecture_code,
                "mesh_code": None,
                "geom": f"SRID=4326;POINT({lon} {lat})",
                "properties": {"name": name},
                "import_batch_id": batch.id,
            }
        ],
    )
    db_session.commit()


def test_gis_layer_features_404_when_not_enabled(
    editor_client: TestClient, dataset: Dataset
) -> None:
    response = editor_client.get(f"/api/datasets/{dataset.id}/gis-layers/school/features")
    assert response.status_code == 404, response.text


def test_gis_layer_features_returns_enabled_data(
    editor_client: TestClient, db_session: Session, project: Project, dataset: Dataset
) -> None:
    _seed_feature(
        db_session, layer_type="school", prefecture_code="13", lon=137.20, lat=36.70, name="対象校"
    )
    _seed_feature(
        db_session,
        layer_type="school",
        prefecture_code="27",
        lon=135.50,
        lat=34.69,
        name="対象外府県",
    )

    layer = ProjectGisLayer(
        project_id=project.id, layer_type="school", enabled=True, prefecture_codes=["13"]
    )
    db_session.add(layer)
    db_session.commit()

    response = editor_client.get(f"/api/datasets/{dataset.id}/gis-layers/school/features")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["truncated"] is False
    names = {feature["properties"]["name"] for feature in body["features"]}
    assert names == {"対象校"}


def test_gis_layer_features_applies_map_bbox(
    editor_client: TestClient, db_session: Session, project: Project, dataset: Dataset
) -> None:
    _seed_feature(
        db_session, layer_type="school", prefecture_code="13", lon=137.20, lat=36.70, name="範囲内"
    )
    _seed_feature(
        db_session, layer_type="school", prefecture_code="13", lon=140.0, lat=40.0, name="範囲外"
    )
    db_session.add(
        ProjectGisLayer(
            project_id=project.id, layer_type="school", enabled=True, prefecture_codes=[]
        )
    )
    db_session.commit()

    response = editor_client.get(
        f"/api/datasets/{dataset.id}/gis-layers/school/features",
        params={"bbox": "137.0,36.0,137.5,37.0"},
    )
    assert response.status_code == 200, response.text
    names = {feature["properties"]["name"] for feature in response.json()["features"]}
    assert names == {"範囲内"}
