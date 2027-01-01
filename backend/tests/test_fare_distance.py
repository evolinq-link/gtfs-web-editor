"""対キロ制（距離帯）の入力（UI 設計 13章 / 対キロ制 A: 距離帯の直接入力）。

**対キロ制はゾーン制の延長である。** 停留所ごとにゾーンを作り、路線に沿った
乗車距離（Shape 優先・無ければ直線距離で近似）に区分を当てて運賃表を作る。
書き込みは `fare_service.apply_zone_matrix` に任せる（`test_fare_table.py` の
`per_stop` と同じ経路）。

`mini_feed_jp4` の Shape（`SHP1`）は S1→S2→S3 の頂点が停留所の座標そのもの
なので、Shape 上の位置差は「S1-S2 + S2-S3 = S1-S3」に厳密に一致する
（1 本の道なり座標であることの直接の確認になる）。この等式は PostGIS の
距離計算の実装に依存しないため、実測値をハードコードせずに検証できる。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.models.gtfs.optional import FareAttribute, FareRule
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="対キロ制")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project, tmp_path: Path) -> Dataset:
    item = Dataset(project_id=project.id, name="対キロ制", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=item.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, item, result)
    db_session.commit()
    return item


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_distance", role="editor")
    return db_client


def route_and_stops(client: TestClient, dataset: Dataset) -> tuple[int, list[dict[str, object]]]:
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])
    stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]
    return route_pk, stops


def preview(client: TestClient, dataset: Dataset, route_pk: int, bands: list[dict]) -> dict:
    response = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/preview",
        json={"route_pk": route_pk, "bands": bands},
    )
    assert response.status_code == 200, response.text
    return response.json()


# =============================================================================
# 読み取り（書き込まない） — 距離の計算
# =============================================================================
def test_preview_uses_shape_position_when_shape_is_available(
    client: TestClient, dataset: Dataset
) -> None:
    """Shape があれば、道なりの位置差で距離を求める（直線距離の近似ではない）。"""
    route_pk, stops = route_and_stops(client, dataset)
    s1, s2, s3 = (str(stop["stop_id"]) for stop in stops)

    result = preview(client, dataset, route_pk, bands=[{"max_km": 1000, "price": "100"}])

    assert result["has_shape_distance"] is True
    assert result["any_approximate"] is False

    distances = {
        (item["origin_id"], item["destination_id"]): item["distance_m"]
        for item in result["entries"]
    }
    d12, d23, d13 = distances[(s1, s2)], distances[(s2, s3)], distances[(s1, s3)]

    assert d12 > 0
    assert d23 > 0
    # **1 本の道なり座標の位置差なので、途中区間の合計に厳密に一致する。**
    # 実測値をハードコードせず、この等式だけで Shape ベースであることを確かめる
    assert d13 == pytest.approx(d12 + d23, abs=1)
    assert result["max_distance_m"] == d13


def test_preview_falls_back_to_straight_line_without_shape(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """Shape が無い路線は、停留所間の直線距離で近似する（`approximate: true`）。"""
    route_pk, stops = route_and_stops(client, dataset)
    s1, s2, s3 = (str(stop["stop_id"]) for stop in stops)

    db_session.execute(
        text("UPDATE trips SET shape_pk = NULL WHERE dataset_id = :ds"), {"ds": dataset.id}
    )
    db_session.commit()

    result = preview(client, dataset, route_pk, bands=[{"max_km": 1000, "price": "100"}])

    assert result["has_shape_distance"] is False
    assert result["any_approximate"] is True
    for item in result["entries"]:
        assert item["approximate"] is True

    distances = {
        (item["origin_id"], item["destination_id"]): item["distance_m"]
        for item in result["entries"]
    }
    # S1・S2・S3 はほぼ一直線上にあるので、直線距離でも合計に近い値になる
    assert distances[(s1, s3)] > distances[(s1, s2)]
    assert distances[(s1, s3)] > distances[(s2, s3)]


def test_preview_rejects_empty_or_descending_bands(client: TestClient, dataset: Dataset) -> None:
    route_pk, _ = route_and_stops(client, dataset)

    empty = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/preview",
        json={"route_pk": route_pk, "bands": []},
    )
    assert empty.status_code == 422

    descending = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/preview",
        json={
            "route_pk": route_pk,
            "bands": [{"max_km": 5, "price": "100"}, {"max_km": 3, "price": "200"}],
        },
    )
    assert descending.status_code == 422


def test_preview_rejects_invalid_price(client: TestClient, dataset: Dataset) -> None:
    route_pk, _ = route_and_stops(client, dataset)

    response = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/preview",
        json={"route_pk": route_pk, "bands": [{"max_km": 5, "price": "abc"}]},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-Infinity", "100000000"])
def test_preview_rejects_non_finite_and_oversized_price(
    client: TestClient, dataset: Dataset, price: str
) -> None:
    route_pk, _ = route_and_stops(client, dataset)

    response = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/preview",
        json={"route_pk": route_pk, "bands": [{"max_km": 5, "price": price}]},
    )

    assert response.status_code == 422, response.text


# =============================================================================
# 適用（ゾーンの割り当て + ゾーン運賃表）
# =============================================================================
def test_apply_bins_by_distance_and_uses_last_band_beyond_the_end(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """区分どおりに金額が付き、最後の区分を超えた区間は最後の区分の金額になる。"""
    route_pk, stops = route_and_stops(client, dataset)
    s1, s2, s3 = (str(stop["stop_id"]) for stop in stops)

    wide = preview(client, dataset, route_pk, bands=[{"max_km": 1000, "price": "0"}])
    distances = {
        (item["origin_id"], item["destination_id"]): item["distance_m"] for item in wide["entries"]
    }
    d12, d23 = distances[(s1, s2)], distances[(s2, s3)]

    # **実測値ぎりぎりでの誤判定を避けるため、境界に余裕を持たせる。**
    # band1 は S1-S2 だけを覆い、band2 は S2-S3 まで覆う（S1-S3 はそれを超える）
    margin_m = 30.0
    bands = [
        {"max_km": (d12 + margin_m) / 1000, "price": "150"},
        {"max_km": (d23 + margin_m) / 1000, "price": "250"},
    ]

    plan = preview(client, dataset, route_pk, bands=bands)
    prices = {
        (item["origin_id"], item["destination_id"]): item["price"] for item in plan["entries"]
    }
    assert prices[(s1, s2)] == "150"
    assert prices[(s2, s3)] == "250"
    # 最後の区分を超えた S1-S3 は、最後の区分（250）の金額のまま
    assert prices[(s1, s3)] == "250"

    applied = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/apply",
        json={"route_pk": route_pk, "bands": bands},
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["mode"] == "distance_band"
    assert result["pairs"] == 3
    assert result["assigned_stops"] == 3

    db_session.expire_all()
    # ゾーンは停留所コードそのもの（対キロ制は停留所と同じ数だけゾーンがある）
    zones = dict(
        db_session.execute(
            text(
                "SELECT stop_id, zone_id FROM stops WHERE dataset_id = :ds AND zone_id IS NOT NULL"
            ),
            {"ds": dataset.id},
        ).all()
    )
    for stop_id, zone_id in zones.items():
        assert zone_id == stop_id

    rules = db_session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()
    assert {rule.route_pk for rule in rules} == {route_pk}
    fares = db_session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    assert {item.fare_id for item in fares} >= {"JPY150", "JPY250"}


def test_apply_twice_does_not_pile_up(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    route_pk, _ = route_and_stops(client, dataset)
    bands = [{"max_km": 1000, "price": "100"}]

    first = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/apply",
        json={"route_pk": route_pk, "bands": bands},
    ).json()
    second = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/apply",
        json={"route_pk": route_pk, "bands": bands},
    ).json()

    assert first["pairs"] == second["pairs"]
    db_session.expire_all()
    rules = db_session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()
    assert len(rules) == second["pairs"]


def test_apply_is_rejected_on_readonly_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    route_pk, _ = route_and_stops(client, dataset)
    dataset.is_readonly = True
    db_session.commit()

    response = client.post(
        f"/api/datasets/{dataset.id}/fares/distance/apply",
        json={"route_pk": route_pk, "bands": [{"max_km": 1000, "price": "100"}]},
    )
    assert response.status_code == 409
