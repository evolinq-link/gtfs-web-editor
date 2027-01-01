"""地図用エンドポイントのテスト（API 設計 6-8）。

**打ち切りを隠さないこと**が要点である。地図から漏れた行を黙って落とすと
「地図に無いから存在しない」という誤解を生む。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.models.gtfs.core import Route, Shape
from app.services import geo_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="地図 API")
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
    login_as(db_client, db_session, username="viewer_geo", role="viewer")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


# =============================================================================
# bbox の解釈
# =============================================================================
def test_parse_bbox_reads_four_values() -> None:
    bbox = geo_service.parse_bbox("139.70,35.67,139.78,35.70")

    assert bbox is not None
    assert bbox.min_lon == 139.70
    assert bbox.max_lat == 35.70


@pytest.mark.parametrize(
    "raw",
    [
        "139.70,35.67,139.78",  # 値が足りない
        "a,b,c,d",  # 数値でない
        "139.78,35.67,139.70,35.70",  # 最小 > 最大
        "200,35.67,201,35.70",  # 経度が範囲外
        "139.70,95,139.78,96",  # 緯度が範囲外
    ],
)
def test_parse_bbox_rejects_bad_input(raw: str) -> None:
    from app.errors import AppError

    with pytest.raises(AppError):
        geo_service.parse_bbox(raw)


def test_parse_bbox_none_for_blank() -> None:
    assert geo_service.parse_bbox(None) is None
    assert geo_service.parse_bbox("  ") is None


def test_limit_is_capped() -> None:
    assert geo_service.normalize_limit(None) == geo_service.DEFAULT_LIMIT
    assert geo_service.normalize_limit(10_000_000) == geo_service.MAX_LIMIT


# =============================================================================
# geo/stops
# =============================================================================
def test_geo_stops_returns_feature_collection(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "geo/stops"))

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert body["truncated"] is False
    assert len(body["features"]) == 4

    feature = body["features"][0]
    assert feature["geometry"]["type"] == "Point"
    lon, lat = feature["geometry"]["coordinates"]
    assert 139 < lon < 141
    assert 35 < lat < 36
    assert feature["properties"]["stop_id"]
    assert feature["properties"]["stop_name"]


def test_geo_stops_filters_by_bbox(client: TestClient, dataset: Dataset) -> None:
    all_stops = client.get(url(dataset, "geo/stops")).json()["features"]
    first = all_stops[0]["geometry"]["coordinates"]

    # 1 点だけを含む極小の bbox
    bbox = f"{first[0] - 0.0001},{first[1] - 0.0001},{first[0] + 0.0001},{first[1] + 0.0001}"
    response = client.get(url(dataset, "geo/stops"), params={"bbox": bbox})

    body = response.json()
    assert 1 <= len(body["features"]) < len(all_stops)


def test_geo_stops_reports_truncation(client: TestClient, dataset: Dataset) -> None:
    """**上限で打ち切ったら必ず知らせる**（API 設計 6-8）。"""
    response = client.get(url(dataset, "geo/stops"), params={"limit": 2})

    body = response.json()
    assert len(body["features"]) == 2
    assert body["truncated"] is True
    # 打ち切ったときは規模を伝える
    assert body["total_in_bbox"] == 4


def test_geo_stops_scoped_to_trip(client: TestClient, dataset: Dataset) -> None:
    trips = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()
    trip_pk = trips["items"][0]["pk"]

    response = client.get(url(dataset, "geo/stops"), params={"trip_pk": trip_pk})

    body = response.json()
    assert 0 < len(body["features"]) <= 4


def test_geo_stops_rejects_bad_bbox(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "geo/stops"), params={"bbox": "1,2,3"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# =============================================================================
# geo/shapes
# =============================================================================
def test_geo_shapes_returns_linestring(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "geo/shapes"))

    assert response.status_code == 200
    body = response.json()
    assert len(body["features"]) == 1

    feature = body["features"][0]
    assert feature["geometry"]["type"] == "LineString"
    assert len(feature["geometry"]["coordinates"]) >= 2
    assert feature["properties"]["shape_id"] == "SHP1"
    assert feature["properties"]["point_count"] == 3


def test_geo_shapes_full_geometry_option(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "geo/shapes"), params={"simplified": "false"})

    body = response.json()
    assert body["features"][0]["properties"]["simplified"] is False


def test_geo_shapes_reports_totals_and_missing_geometry(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """総数・表示範囲内・座標なしを返し、非表示理由を画面で説明できる。"""
    db_session.add(Shape(dataset_id=dataset.id, shape_id="SHP_NONE"))
    db_session.commit()

    body = client.get(url(dataset, "geo/shapes")).json()

    assert body["total"] == 2
    assert body["total_without_geometry"] == 1
    assert body["total_in_bbox"] == 1
    assert body["truncated"] is False
    assert len(body["features"]) == 1


def test_geo_shapes_reports_truncation_with_total(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """上限で打ち切ったら件数と総数を返す（黙って落とさない）。"""
    db_session.add(Shape(dataset_id=dataset.id, shape_id="SHP_NONE"))
    db_session.commit()
    from geoalchemy2.elements import WKTElement

    db_session.add(
        Shape(
            dataset_id=dataset.id,
            shape_id="SHP2",
            geom=WKTElement("LINESTRING(139.7 35.6, 139.8 35.7)", srid=4326),
            point_count=2,
        )
    )
    db_session.commit()

    body = client.get(url(dataset, "geo/shapes"), params={"limit": 1}).json()

    assert len(body["features"]) == 1
    assert body["truncated"] is True
    assert body["total"] == 3
    assert body["total_without_geometry"] == 1
    assert body["total_in_bbox"] == 2


# =============================================================================
# bounds
# =============================================================================
def test_bounds_covers_all_stops(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "geo/bounds"))

    bounds = response.json()["bounds"]
    assert bounds is not None
    assert bounds["min_lon"] < bounds["max_lon"]
    assert bounds["min_lat"] < bounds["max_lat"]


def test_bounds_is_null_for_empty_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    empty = Dataset(
        project_id=dataset.project_id, name="空", source_type="upload", status="created"
    )
    db_session.add(empty)
    db_session.commit()

    response = client.get(f"/api/datasets/{empty.id}/geo/bounds")

    assert response.status_code == 200
    assert response.json()["bounds"] is None


# =============================================================================
# trip の地図一式（要件14）
# =============================================================================
def test_trip_map_returns_everything_in_one_request(client: TestClient, dataset: Dataset) -> None:
    trip_pk = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]["pk"]

    response = client.get(url(dataset, f"trips/{trip_pk}/map"))

    assert response.status_code == 200
    body = response.json()

    assert body["trip"]["trip_id"] == "T1"
    assert body["trip"]["route"]["route_id"] == "R1"
    assert body["shape"]["shape_id"] == "SHP1"
    assert body["shape"]["geometry"]["type"] == "LineString"
    assert body["stops_truncated"] is False

    stops = body["stops"]
    assert [item["stop_sequence"] for item in stops] == sorted(
        item["stop_sequence"] for item in stops
    )
    assert stops[0]["stop"]["stop_name"]
    assert stops[0]["geometry"]["type"] == "Point"
    # 時刻は読める形で返す（要件11）
    assert stops[0]["arrival_time"].count(":") == 2


def test_trip_map_shape_is_null_without_shape(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """Shape を持たない Trip では `shape: null`。空の LineString を作らない。"""
    from sqlalchemy import text

    trip_pk = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]["pk"]
    db_session.execute(text("UPDATE trips SET shape_pk = NULL WHERE pk = :pk"), {"pk": trip_pk})
    db_session.commit()

    body = client.get(url(dataset, f"trips/{trip_pk}/map")).json()

    assert body["shape"] is None


def test_trip_map_404_for_unknown_trip(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "trips/99999999/map")).status_code == 404


# =============================================================================
# route の地図一式
# =============================================================================
def test_route_map_includes_shapes_and_stops(client: TestClient, dataset: Dataset) -> None:
    route_pk = client.get(url(dataset, "routes")).json()["items"][0]["pk"]

    response = client.get(url(dataset, f"routes/{route_pk}/map"))

    assert response.status_code == 200
    body = response.json()
    assert body["route"]["route_id"] == "R1"
    assert body["trip_count"] == 2
    assert body["shapes"]
    assert body["shapes"][0]["trip_count"] == 2
    assert body["shapes_truncated"] is False
    assert body["shapes_total"] == len(body["shapes"])
    assert body["stops"]["type"] == "FeatureCollection"


def test_trip_map_reports_truncated_stops(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """便の停留所が上限を超えたら `stops_truncated` で知らせる（受入条件 AC-09）。"""
    monkeypatch.setattr(geo_service, "MAX_STOPS_PER_TRIP", 1)
    trip_pk = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]["pk"]

    body = client.get(url(dataset, f"trips/{trip_pk}/map")).json()

    assert body["stops_truncated"] is True
    assert len(body["stops"]) == 1


def test_route_map_reports_truncated_shapes(db_session: Session, dataset: Dataset) -> None:
    """路線の形状が上限を超えたら `shapes_truncated` で知らせる（受入条件 AC-09）。"""
    route = db_session.scalars(
        select(Route).where(Route.dataset_id == dataset.id, Route.route_id == "R1")
    ).one()

    full = geo_service.route_map(db_session, dataset, route.pk)
    cut = geo_service.route_map(db_session, dataset, route.pk, shape_limit=len(full["shapes"]) - 1)

    assert full["shapes_truncated"] is False
    assert cut["shapes_truncated"] is True
    assert len(cut["shapes"]) == len(full["shapes"]) - 1
    assert cut["shapes_total"] == len(full["shapes"])


def test_route_map_404_for_unknown_route(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "routes/99999999/map")).status_code == 404


def test_geo_requires_authentication(db_client: TestClient, dataset: Dataset) -> None:
    assert db_client.get(url(dataset, "geo/stops")).status_code == 401
