"""停留所を選んで便を作る API のテスト。

- 選んだ順に stop_sequence が採番され、時刻は空欄で作られる
- 同じ停留所を 2 回選ぶ折り返し便も作れる
- 途中で失敗したら便も停車も残らない（1 トランザクション）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, StopTime, Trip
from app.services import audit_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="Trip from stops")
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
    login_as(db_client, db_session, username="editor_from_stops", role="editor")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def find_row(client: TestClient, dataset: Dataset, resource: str, **params: str) -> dict[str, Any]:
    items = client.get(url(dataset, resource), params=params).json()["items"]
    assert items, f"{resource} {params} が見つかりません"
    return items[0]


def stop_times_of(client: TestClient, dataset: Dataset, trip_pk: int) -> list[dict[str, Any]]:
    return client.get(url(dataset, f"trips/{trip_pk}/stop-times")).json()["items"]


def base_payload(client: TestClient, dataset: Dataset, **overrides: Any) -> dict[str, Any]:
    route = find_row(client, dataset, "routes", route_id="R1")
    service = find_row(client, dataset, "services", service_id="WEEKDAY")
    shape = find_row(client, dataset, "shapes", shape_id="SHP1")
    s1 = find_row(client, dataset, "stops", stop_id="S1")
    s2 = find_row(client, dataset, "stops", stop_id="S2")
    s3 = find_row(client, dataset, "stops", stop_id="S3")
    payload: dict[str, Any] = {
        "trip_id": "T_NEW",
        "route_pk": route["pk"],
        "service_pk": service["pk"],
        "shape_pk": shape["pk"],
        "stop_pks": [s1["pk"], s2["pk"], s3["pk"]],
    }
    payload.update(overrides)
    return payload


def test_create_trip_from_stops_in_selected_order(client: TestClient, dataset: Dataset) -> None:
    payload = base_payload(
        client,
        dataset,
        trip_id="T_LOOP",
        trip_headsign="折り返し",
        direction_id=1,
    )
    # 同じ停留所をもう一度選ぶ折り返し（S1 → S2 → S3 → S1）
    payload["stop_pks"] = [*payload["stop_pks"], payload["stop_pks"][0]]

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 201, response.text
    body = response.json()
    trip = body["trip"]
    assert trip["trip_id"] == "T_LOOP"
    assert trip["trip_headsign"] == "折り返し"
    assert trip["direction_id"] == 1
    assert trip["shape_id"]["pk"] == payload["shape_pk"]
    assert trip["route_id"]["route_id"] == "R1"
    assert trip["service_id"]["service_id"] == "WEEKDAY"
    assert body["stop_times"] == 4

    rows = stop_times_of(client, dataset, trip["pk"])
    assert [row["stop_sequence"] for row in rows] == [1, 2, 3, 4]
    assert [row["stop_id"]["pk"] for row in rows] == payload["stop_pks"]
    # 時刻は空欄で作る（作成後に便編集で入力する）
    assert all(row["arrival_time"] is None for row in rows)
    assert all(row["departure_time"] is None for row in rows)


def test_create_trip_from_stops_rolls_back_when_stop_times_fail(
    client: TestClient,
    dataset: Dataset,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """停車の登録で失敗したら、便だけ残らない。"""
    payload = base_payload(client, dataset, trip_id="T_FAIL")
    trips_before = db_session.scalar(
        select(func.count()).select_from(Trip).where(Trip.dataset_id == dataset.id)
    )
    stops_before = db_session.scalar(select(func.count()).select_from(StopTime))

    original_record = audit_service.record
    calls = {"count": 0}

    def fail_second_audit(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("audit write failure")
        return original_record(*args, **kwargs)

    monkeypatch.setattr(audit_service, "record", fail_second_audit)

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 500
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Trip)
            .where(Trip.dataset_id == dataset.id, Trip.trip_id == "T_FAIL")
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count()).select_from(Trip).where(Trip.dataset_id == dataset.id)
        )
        == trips_before
    )
    assert db_session.scalar(select(func.count()).select_from(StopTime)) == stops_before


def test_create_trip_from_stops_rejects_unknown_stop(client: TestClient, dataset: Dataset) -> None:
    payload = base_payload(client, dataset, trip_id="T_BAD_STOP")
    payload["stop_pks"] = [payload["stop_pks"][0], 99999999]

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["details"]["field"] == "stop_pks"
    assert error["details"]["values"] == [99999999]
    trips = client.get(url(dataset, "trips"), params={"trip_id": "T_BAD_STOP"}).json()["items"]
    assert trips == []


def test_create_trip_from_stops_requires_two_stops(client: TestClient, dataset: Dataset) -> None:
    payload = base_payload(client, dataset, trip_id="T_ONE")
    payload["stop_pks"] = payload["stop_pks"][:1]

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 422


def test_create_trip_from_stops_rejects_consecutive_duplicate_stop(
    client: TestClient, dataset: Dataset
) -> None:
    payload = base_payload(client, dataset, trip_id="T_CONSECUTIVE")
    first = payload["stop_pks"][0]
    payload["stop_pks"] = [first, first, payload["stop_pks"][1]]

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["details"]["field"] == "stop_pks"
    assert error["details"]["index"] == 2
    trips = client.get(url(dataset, "trips"), params={"trip_id": "T_CONSECUTIVE"}).json()["items"]
    assert trips == []


def test_create_trip_from_stops_rejects_duplicate_trip_id(
    client: TestClient, dataset: Dataset
) -> None:
    existing = find_row(client, dataset, "trips", trip_id="T1")
    original_count = len(stop_times_of(client, dataset, existing["pk"]))
    payload = base_payload(client, dataset, trip_id="T1")

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_GTFS_ID"
    assert len(stop_times_of(client, dataset, existing["pk"])) == original_count


def test_create_trip_from_stops_without_shape(client: TestClient, dataset: Dataset) -> None:
    payload = base_payload(client, dataset, trip_id="T_NO_SHAPE")
    payload.pop("shape_pk")

    response = client.post(url(dataset, "trips/from-stops"), json=payload)

    assert response.status_code == 201, response.text
    assert response.json()["trip"]["shape_id"] is None

    # 作成後に便編集で時刻を入れられる（NULL 時刻の行を更新できる）
    trip = response.json()["trip"]
    rows = stop_times_of(client, dataset, trip["pk"])
    updated = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{rows[0]['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:00:00",
            "departure_time": "07:00:00",
            "shift_following": False,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["stop_time"]["departure_time"] == "07:00:00"
