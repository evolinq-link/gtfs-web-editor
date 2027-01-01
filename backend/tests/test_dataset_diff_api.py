"""改正差分（Dataset 同士の比較）のテスト。

`mini_feed_jp4` を 2 つの Dataset へ同じ内容で取り込み、`target` 側だけを
直接 DB で書き換えて「改正後」を模す。内部 pk は Dataset ごとに振り直される
ため、自然キー（route_id / stop_id / trip_id）で対応づけられていることを
確かめるのがこのテストの核心になる。
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.models.gtfs.core import Calendar, Route, Service, Stop, StopTime, Trip
from app.services import dataset_diff_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


def _import(db_session: Session, tmp_path: Path, name: str) -> Dataset:
    project = make_project(db_session, name=f"改正差分-{name}")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name=name, source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / f"{name}.zip")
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
def base_dataset(db_session: Session, tmp_path: Path) -> Dataset:
    return _import(db_session, tmp_path, "base")


@pytest.fixture
def target_dataset(db_session: Session, tmp_path: Path) -> Dataset:
    return _import(db_session, tmp_path, "target")


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="viewer_diff", role="viewer")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


# =============================================================================
# サービス層
# =============================================================================
def test_identical_datasets_have_no_changes(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    comparison = dataset_diff_service.compare_datasets(db_session, base_dataset, target_dataset)

    for table_diff in comparison.tables:
        assert table_diff.added == [], table_diff.table
        assert table_diff.removed == [], table_diff.table
        assert table_diff.changed == [], table_diff.table
        assert table_diff.unchanged_count > 0, table_diff.table


def test_route_field_change_is_detected(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    route = db_session.scalars(
        select(Route).where(Route.dataset_id == target_dataset.id, Route.route_id == "R1")
    ).one()
    route.route_long_name = "新しい系統名"
    db_session.commit()

    comparison = dataset_diff_service.compare_datasets(db_session, base_dataset, target_dataset)
    routes_diff = next(t for t in comparison.tables if t.table == "routes")

    assert len(routes_diff.changed) == 1
    assert routes_diff.changed[0].key == "R1"
    fields = {c.field: (c.before, c.after) for c in routes_diff.changed[0].changes}
    assert fields["route_long_name"] == ("市内循環線", "新しい系統名")


def test_removed_and_added_trip(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == target_dataset.id, Trip.trip_id == "T2")
    ).one()
    db_session.delete(trip)
    db_session.commit()

    comparison = dataset_diff_service.compare_datasets(db_session, base_dataset, target_dataset)
    trips_diff = next(t for t in comparison.tables if t.table == "trips")

    assert [row.key for row in trips_diff.removed] == ["T2"]
    assert trips_diff.added == []


def test_added_trip_stop_and_service_changes_in_the_same_project(
    client: TestClient, db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    """同じプロジェクトの 2 つの Dataset を比べ、追加・削除・変更が表ごとに出る
    （受入条件 AC-17）。base から T2 を消すと target 側では「追加」になる。"""
    target_dataset.project_id = base_dataset.project_id
    base_trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == base_dataset.id, Trip.trip_id == "T2")
    ).one()
    db_session.delete(base_trip)
    stop = db_session.scalars(
        select(Stop).where(Stop.dataset_id == target_dataset.id, Stop.stop_id == "S1")
    ).one()
    stop.stop_name = "市役所前（新）"
    calendar = db_session.scalars(
        select(Calendar)
        .join(Service, Service.pk == Calendar.service_pk)
        .where(Service.dataset_id == target_dataset.id)
        .order_by(Service.service_id)
    ).first()
    assert calendar is not None
    calendar.end_date = calendar.end_date + timedelta(days=30)
    db_session.commit()

    response = client.get(url(base_dataset, f"compare/{target_dataset.id}"))

    assert response.status_code == 200, response.text
    tables = {item["table"]: item for item in response.json()["tables"]}
    assert [row["key"] for row in tables["trips"]["added"]] == ["T2"]
    assert tables["trips"]["removed"] == []
    stop_change = next(row for row in tables["stops"]["changed"] if row["key"] == "S1")
    assert {c["field"]: c["after"] for c in stop_change["changes"]} == {
        "stop_name": "市役所前（新）"
    }
    service_changes = tables["services"]["changed"]
    assert len(service_changes) == 1
    assert {c["field"] for c in service_changes[0]["changes"]} == {"end_date"}
    assert tables["routes"]["added"] == tables["routes"]["removed"] == []


def test_stop_time_change_shows_up_as_trip_change(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == target_dataset.id, Trip.trip_id == "T1")
    ).one()
    stop_time = db_session.scalars(
        select(StopTime).where(StopTime.trip_pk == trip.pk, StopTime.stop_sequence == 2)
    ).one()
    assert stop_time.departure_time is not None
    stop_time.departure_time = stop_time.departure_time + 300
    db_session.commit()

    comparison = dataset_diff_service.compare_datasets(db_session, base_dataset, target_dataset)
    trips_diff = next(t for t in comparison.tables if t.table == "trips")

    changed = next(row for row in trips_diff.changed if row.key == "T1")
    fields = {c.field for c in changed.changes}
    assert fields == {"stop_times"}


def test_trip_stop_times_diff_returns_both_sides(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == target_dataset.id, Trip.trip_id == "T1")
    ).one()
    stop_time = db_session.scalars(
        select(StopTime).where(StopTime.trip_pk == trip.pk, StopTime.stop_sequence == 2)
    ).one()
    assert stop_time.departure_time is not None
    stop_time.departure_time = stop_time.departure_time + 300
    db_session.commit()

    result = dataset_diff_service.trip_stop_times_diff(
        db_session, base_dataset, target_dataset, "T1"
    )

    assert result.trip_id == "T1"
    assert [row.departure_time for row in result.base] == ["07:00:00", "07:05:00", "07:12:00"]
    assert [row.departure_time for row in result.target] == ["07:00:00", "07:10:00", "07:12:00"]


def test_trip_stop_times_diff_unknown_trip_is_not_found(
    db_session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    with pytest.raises(NotFoundError):
        dataset_diff_service.trip_stop_times_diff(
            db_session, base_dataset, target_dataset, "NO_SUCH_TRIP"
        )


# =============================================================================
# API
# =============================================================================
def test_compare_api_returns_all_tables(
    client: TestClient, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    response = client.get(url(base_dataset, f"compare/{target_dataset.id}"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["base_dataset_id"] == base_dataset.id
    assert body["target_dataset_id"] == target_dataset.id
    assert {t["table"] for t in body["tables"]} == {"routes", "stops", "services", "trips"}


def test_trip_diff_api(
    db_session: Session, client: TestClient, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    response = client.get(url(base_dataset, f"compare/{target_dataset.id}/trips/T1"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trip_id"] == "T1"
    assert len(body["base"]) == 3
    assert len(body["target"]) == 3


def test_trip_diff_api_unknown_trip_is_404(
    client: TestClient, base_dataset: Dataset, target_dataset: Dataset
) -> None:
    response = client.get(url(base_dataset, f"compare/{target_dataset.id}/trips/NOPE"))

    assert response.status_code == 404
