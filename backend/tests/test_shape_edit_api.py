"""Shape 編集のテスト（要件20 / 21 / 23 / API 設計 6-6）。

**M7 の受入条件を直接検証する。**
  - Stop A→B を bus costing で結び、Preview を見て保存できる
  - 共有されている形状を**既定で上書きしない**（1 便の修正が他便へ波及しない）
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.integrations.routing import reset_routing_adapter
from app.models import Dataset
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="Shape 編集", plan="basic")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=ds.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, ds, result)
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_shape", role="editor")
    return db_client


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """経路探索を Fake に切り替える（外部サービスを使わない）。"""
    monkeypatch.setenv("ROUTING_ENGINE", "fake")
    from app.config import get_settings

    get_settings.cache_clear()
    reset_routing_adapter()
    yield
    get_settings.cache_clear()
    reset_routing_adapter()


@pytest.fixture
def no_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """経路探索を未構成に切り替える。**開発環境の .env 設定に依存させない**。"""
    monkeypatch.setenv("ROUTING_ENGINE", "none")
    from app.config import get_settings

    get_settings.cache_clear()
    reset_routing_adapter()
    yield
    get_settings.cache_clear()
    reset_routing_adapter()


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def get_shape(client: TestClient, dataset: Dataset) -> dict[str, Any]:
    return client.get(url(dataset, "shapes")).json()["items"][0]


def points_of(client: TestClient, dataset: Dataset, shape_pk: int) -> list[dict[str, Any]]:
    return client.get(url(dataset, f"shapes/{shape_pk}/points")).json()["items"]


# =============================================================================
# 共有状況（要件20）
# =============================================================================
def test_usage_reports_sharing_trips(client: TestClient, dataset: Dataset) -> None:
    """**保存前に共有状況を見せる。** fixture は 2 便が同じ形状を共有している。"""
    shape = get_shape(client, dataset)

    response = client.get(url(dataset, f"shapes/{shape['pk']}/usage"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trip_count"] == 2
    assert body["shared"] is True
    assert {item["trip_id"] for item in body["trips"]} == {"T1", "T2"}


# =============================================================================
# 保存（要件20 / 21）
# =============================================================================
def test_new_shape_mode_does_not_touch_other_trips(client: TestClient, dataset: Dataset) -> None:
    """**既定の new_shape では他の便に影響しない**（M7 の受入条件）。

    1 便の経路を直したつもりで、同じ形状を共有する全便が変わるのが
    最も避けたい事故である（要件20）。
    """
    shape = get_shape(client, dataset)
    before = points_of(client, dataset, shape["pk"])
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    other = client.get(url(dataset, "trips"), params={"trip_id": "T2"}).json()["items"][0]

    response = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "apply_to_trip_pk": trip["pk"],
            "points": [
                {"shape_pt_lat": 35.6800, "shape_pt_lon": 139.7600},
                {"shape_pt_lat": 35.6850, "shape_pt_lon": 139.7650},
                {"shape_pt_lat": 35.6900, "shape_pt_lon": 139.7700},
            ],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "new_shape"
    assert body["created_shape"] is True
    assert body["shape"]["pk"] != shape["pk"]
    assert body["shape"]["shape_id"] == "SHP1_2"
    assert body["shape"]["point_count"] == 3
    assert body["affected_trips"] == 1

    # T1 は新しい形状、T2 は元の形状のまま
    updated_trip = client.get(url(dataset, f"trips/{trip['pk']}")).json()
    unchanged_trip = client.get(url(dataset, f"trips/{other['pk']}")).json()
    assert updated_trip["shape_id"]["pk"] == body["shape"]["pk"]
    assert unchanged_trip["shape_id"]["pk"] == shape["pk"]

    # 元の形状の点列は変わっていない
    assert len(points_of(client, dataset, shape["pk"])) == len(before)


def test_new_shape_mode_requires_target_trip(client: TestClient, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)

    response = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "apply_to_trip_pk"


def test_overwrite_mode_affects_all_sharing_trips(client: TestClient, dataset: Dataset) -> None:
    """`overwrite` は明示したときだけ。**影響した便の数を返す。**"""
    shape = get_shape(client, dataset)

    response = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_shape"] is False
    assert body["shape"]["pk"] == shape["pk"]
    assert body["shape"]["point_count"] == 2
    # 2 便に影響したことを隠さない
    assert body["affected_trips"] == 2


def test_points_are_renumbered_from_array_order(client: TestClient, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)

    client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.70, "shape_pt_lon": 139.80},
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    rows = points_of(client, dataset, shape["pk"])
    assert [item["shape_pt_sequence"] for item in rows] == [1, 2, 3]
    assert rows[0]["shape_pt_lat"] == pytest.approx(35.70)


def test_geometry_is_regenerated_on_save(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`geom` と簡略化ジオメトリを作り直す（設計書 D-8）。"""
    shape = get_shape(client, dataset)

    client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
                {"shape_pt_lat": 35.70, "shape_pt_lon": 139.78},
            ],
        },
    )

    row = db_session.execute(
        text(
            "SELECT ST_NumPoints(geom), geom_simplified IS NOT NULL, geom_stale, "
            "       total_distance_m FROM shapes WHERE pk = :pk"
        ),
        {"pk": shape["pk"]},
    ).one()

    assert row[0] == 3
    assert row[1] is True
    assert row[2] is False
    assert row[3] > 0


def test_save_rejects_stale_version(client: TestClient, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)

    response = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"] + 5,
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_save_rejects_single_point(client: TestClient, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)

    response = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [{"shape_pt_lat": 35.68, "shape_pt_lon": 139.76}],
        },
    )

    assert response.status_code == 422


def test_save_is_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)
    client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    row = db_session.execute(
        text(
            "SELECT summary FROM audit_logs WHERE dataset_id = :ds "
            "AND action = 'GENERATE_SHAPE' ORDER BY id DESC LIMIT 1"
        ),
        {"ds": dataset.id},
    ).first()

    assert row is not None
    assert "点列を保存" in row[0]


# =============================================================================
# 距離の再計算（要件23）
# =============================================================================
def test_recalc_dist_is_dry_run_by_default(client: TestClient, dataset: Dataset) -> None:
    """**既定では書き換えない。** 算出方法と影響行数を返す（要件23）。"""
    shape = get_shape(client, dataset)
    before = [item["shape_dist_traveled"] for item in points_of(client, dataset, shape["pk"])]

    response = client.post(url(dataset, f"shapes/{shape['pk']}/recalc-dist"), json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["algorithm"] == "cumulative_geodesic"
    assert body["affected_rows"] == 3
    assert body["preview"][0]["after"] == 0.0
    assert body["preview"][-1]["after"] > 0

    after = [item["shape_dist_traveled"] for item in points_of(client, dataset, shape["pk"])]
    assert after == before


def test_recalc_dist_applies_with_explicit_flag(client: TestClient, dataset: Dataset) -> None:
    shape = get_shape(client, dataset)

    response = client.post(
        url(dataset, f"shapes/{shape['pk']}/recalc-dist"),
        json={"version": shape["version"], "dry_run": False},
    )

    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True

    rows = points_of(client, dataset, shape["pk"])
    distances = [item["shape_dist_traveled"] for item in rows]
    assert distances[0] == 0
    # 単調増加している
    assert distances == sorted(distances)


def test_recalc_dist_uses_detected_unit(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**取り込み時に推定した単位へ合わせる**（要件23 の一貫性）。

    元フィードが km なら km で書き戻す。m のまま書くと Export で桁が変わる。
    """
    shape = get_shape(client, dataset)
    db_session.execute(
        text("UPDATE shapes SET dist_unit = 'km' WHERE pk = :pk"), {"pk": shape["pk"]}
    )
    db_session.commit()

    body = client.post(
        url(dataset, f"shapes/{shape['pk']}/recalc-dist"),
        json={"version": shape["version"], "dry_run": False},
    ).json()

    assert body["unit"] == "km"
    rows = points_of(client, dataset, shape["pk"])
    # fixture の形状は約 1km。km 単位なら 2 未満に収まる
    assert 0 < rows[-1]["shape_dist_traveled"] < 2


def test_recalc_dist_rejects_unknown_unit(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    shape = get_shape(client, dataset)
    db_session.execute(
        text("UPDATE shapes SET dist_unit = 'unknown' WHERE pk = :pk"), {"pk": shape["pk"]}
    )
    db_session.commit()

    response = client.post(url(dataset, f"shapes/{shape['pk']}/recalc-dist"), json={})

    assert response.status_code == 422
    assert "dist_unit" in response.json()["error"]["details"]


# =============================================================================
# 経路探索 → Preview → 保存（M7 の受入条件）
# =============================================================================
def test_route_preview_then_save(client: TestClient, dataset: Dataset, fake_engine: None) -> None:
    """**Stop A→B を bus costing で結び、Preview を見て保存できる。**

    経路探索は保存しない（応答に shape_pk が無い）。保存は
    `PUT /shapes/{pk}/points` を明示的に呼んだときだけ起こる（要件22）。
    """
    stops = client.get(url(dataset, "stops"), params={"sort": "stop_id"}).json()["items"]
    origin = next(item for item in stops if item["stop_lat"] is not None)
    destination = next(
        item for item in reversed(stops) if item["stop_lat"] is not None and item != origin
    )

    # 1) capabilities で使えることを確認
    capabilities = client.get("/api/routing/capabilities").json()
    assert capabilities["configured"] is True
    assert capabilities["default_costing"] == "bus"

    # 2) 経路探索（Preview）。保存はされない
    preview = client.post(
        url(dataset, "routing/route"),
        json={
            "waypoints": [
                {"lat": origin["stop_lat"], "lon": origin["stop_lon"]},
                {"lat": destination["stop_lat"], "lon": destination["stop_lon"]},
            ],
            "costing": "bus",
            "simplify_tolerance_m": 5.0,
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["engine"]["costing"] == "bus"
    assert body["geometry"]["type"] == "LineString"
    assert body["simplification"]["output_points"] <= body["simplification"]["input_points"]
    assert "shape_pk" not in preview.text

    # 3) Preview の点列を保存する
    shape = get_shape(client, dataset)
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    saved = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "apply_to_trip_pk": trip["pk"],
            "recalc_dist": True,
            "points": [
                {"shape_pt_lat": lat, "shape_pt_lon": lon}
                for lon, lat in body["geometry"]["coordinates"]
            ],
        },
    )

    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["created_shape"] is True
    assert result["shape"]["point_count"] == body["point_count"]
    # 距離も同時に埋まる（要件23）
    assert result["recalculated_dist"]["applied"] is True


def test_shape_candidate_from_trip(client: TestClient, dataset: Dataset, fake_engine: None) -> None:
    """Trip の停留所列から候補を作る（API 設計 7章）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/shape-candidate"),
        json={"costing": "bus", "simplify_tolerance_m": 10.0},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["waypoints_used"]) >= 2
    assert body["trip"]["trip_id"] == "T1"
    assert body["geometry"]["coordinates"]


def test_shape_candidate_requires_configured_engine(
    client: TestClient, dataset: Dataset, no_engine: None
) -> None:
    """未構成なら 409。**手動編集は影響を受けない**（設計書 H-1）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/shape-candidate"), json={"costing": "bus"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ROUTING_NOT_CONFIGURED"

    # 同じ状態で手動保存はできる
    shape = get_shape(client, dataset)
    manual = client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )
    assert manual.status_code == 200


def test_shape_candidate_straight_line_works_without_engine(
    client: TestClient, dataset: Dataset, no_engine: None
) -> None:
    """**`mode=straight_line` はエンジンが無くても使える。**

    「軽い下書きを既定にする」ための経路。停留所を直線で結ぶだけなので、
    経路探索エンジンの設定（利用者ごとの API キー）を待たない。
    """
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/shape-candidate"),
        json={"mode": "straight_line"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["waypoints_used"]) >= 2
    # 補間しない。停留所の数だけ点ができる（道路探索と違い点数が増えない）
    assert len(body["geometry"]["coordinates"]) == len(body["waypoints_used"])
    assert any(warning["code"] == "STRAIGHT_LINE" for warning in body["warnings"])


def test_viewer_cannot_save_shape(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    login_as(db_client, db_session, username="viewer_shape", role="viewer")
    shape = get_shape(db_client, dataset)

    response = db_client.put(
        url(dataset, f"shapes/{shape['pk']}/points"),
        json={
            "version": shape["version"],
            "mode": "overwrite",
            "points": [
                {"shape_pt_lat": 35.68, "shape_pt_lon": 139.76},
                {"shape_pt_lat": 35.69, "shape_pt_lon": 139.77},
            ],
        },
    )

    assert response.status_code == 403
