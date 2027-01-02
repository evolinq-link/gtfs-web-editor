"""Trip 複製・時刻シフト・停車列置換・運行日編集のテスト（要件17 / 18 / 24）。

**M6 の受入条件を直接検証する。**
  - Trip 複製で stop_times が複製される
  - **25:30 を跨ぐシフトが正しい**（GTFS の 24 時間超表記を壊さない）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Trip
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="Trip 編集")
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
    login_as(db_client, db_session, username="editor_trip", role="editor")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def get_trip(client: TestClient, dataset: Dataset, trip_id: str) -> dict[str, Any]:
    body = client.get(url(dataset, "trips"), params={"trip_id": trip_id}).json()
    assert body["items"], f"{trip_id} が無い"
    return body["items"][0]


def stop_times_of(client: TestClient, dataset: Dataset, trip_pk: int) -> list[dict[str, Any]]:
    return client.get(url(dataset, f"trips/{trip_pk}/stop-times")).json()["items"]


# =============================================================================
# Trip 複製（要件17）
# =============================================================================
def test_copy_duplicates_stop_times(client: TestClient, dataset: Dataset) -> None:
    """**Trip 複製で stop_times が複製される**（M6 の受入条件）。"""
    trip = get_trip(client, dataset, "T1")
    original = stop_times_of(client, dataset, trip["pk"])

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]}
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["trip"]["trip_id"] == "T1_copy"
    assert body["copied"]["stop_times"] == len(original)
    assert body["id_generation"]["rule"] == "suffix_copy"

    copied = stop_times_of(client, dataset, body["trip"]["pk"])
    assert [item["stop_sequence"] for item in copied] == [
        item["stop_sequence"] for item in original
    ]
    assert [item["arrival_time"] for item in copied] == [item["arrival_time"] for item in original]


def test_copy_shares_service_and_shape(client: TestClient, dataset: Dataset) -> None:
    """`service_pk` / `shape_pk` 省略時は**元 Trip と共有**する（要件17）。

    複製ごとに Shape の実体を増やすと、同じ形状が量産される。
    """
    trip = get_trip(client, dataset, "T1")

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]}
    ).json()

    assert body["trip"]["shape_id"]["pk"] == trip["shape_id"]["pk"]
    assert body["trip"]["service_id"]["pk"] == trip["service_id"]["pk"]


def test_copy_generates_unique_ids_on_collision(client: TestClient, dataset: Dataset) -> None:
    """2 回目は `_copy_2` になる（設計書 H-5）。"""
    trip = get_trip(client, dataset, "T1")

    first = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]}
    ).json()
    second = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]}
    ).json()

    assert first["trip"]["trip_id"] == "T1_copy"
    assert second["trip"]["trip_id"] == "T1_copy_2"
    assert second["id_generation"]["attempts"] == 2


def test_copy_with_explicit_id(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "new_trip_id": "T1_1830"},
    ).json()

    assert body["trip"]["trip_id"] == "T1_1830"
    assert body["id_generation"]["rule"] == "explicit"


def test_copy_rejects_duplicate_explicit_id(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "new_trip_id": "T2"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_GTFS_ID"


def test_copy_with_time_shift(client: TestClient, dataset: Dataset) -> None:
    """「30 分後の便を作る」を 1 操作で（設計書 H-5）。"""
    trip = get_trip(client, dataset, "T1")
    original = stop_times_of(client, dataset, trip["pk"])

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "time_shift_minutes": 30},
    ).json()

    copied = stop_times_of(client, dataset, body["trip"]["pk"])
    assert original[0]["arrival_time"] == "07:00:00"
    assert copied[0]["arrival_time"] == "07:30:00"


def test_copy_with_delta_seconds(client: TestClient, dataset: Dataset) -> None:
    """**秒単位のシフトも受ける。**

    フロントは「1 番目の停留所の新しい出発時刻」から差分を秒で計算する
    （分に丸めると 30 秒のようなずれが生まれるため）。
    """
    trip = get_trip(client, dataset, "T1")
    original = stop_times_of(client, dataset, trip["pk"])

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "delta_seconds": 90},
    ).json()

    copied = stop_times_of(client, dataset, body["trip"]["pk"])
    assert original[0]["arrival_time"] == "07:00:00"
    assert copied[0]["arrival_time"] == "07:01:30"


def test_copy_of_night_trip_with_shift_keeps_over_24h_notation(
    client: TestClient, dataset: Dataset
) -> None:
    """深夜便（24:50 / 25:00 / 25:30）を 45 分後へ複製する（受入条件 AC-11）。

    複製した便は 25:35 / 25:45 / 26:15 になり、元の便は変わらない。
    """
    trip = get_trip(client, dataset, "T2")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "time_shift_minutes": 45},
    )

    assert response.status_code == 201, response.text
    copied = stop_times_of(client, dataset, response.json()["trip"]["pk"])
    assert [item["arrival_time"] for item in copied] == ["25:35:00", "25:45:00", "26:15:00"]
    assert copied[0]["departure_time"] == "25:35:00"
    original = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in original] == ["24:50:00", "25:00:00", "25:30:00"]


def test_copy_with_shift_below_zero_is_rejected(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    """複製でも 0 時より前になるシフトは 422 になり、便は増えない（受入条件 AC-11）。"""
    trip = get_trip(client, dataset, "T1")
    trips_before = db_session.scalar(
        select(func.count()).select_from(Trip).where(Trip.dataset_id == dataset.id)
    )

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"),
        json={"version": trip["version"], "time_shift_minutes": -600},
    )

    assert response.status_code == 422, response.text
    db_session.expire_all()
    trips_after = db_session.scalar(
        select(func.count()).select_from(Trip).where(Trip.dataset_id == dataset.id)
    )
    assert trips_after == trips_before


def test_copy_rejects_stale_version(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"] + 5}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_copy_is_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")
    client.post(url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]})

    row = db_session.execute(
        text(
            "SELECT summary FROM audit_logs WHERE dataset_id = :ds AND action = 'COPY_TRIP' "
            "ORDER BY id DESC LIMIT 1"
        ),
        {"ds": dataset.id},
    ).first()

    assert row is not None
    assert "複製" in row[0]


# =============================================================================
# 時刻シフト（要件18）
# =============================================================================
def test_shift_dry_run_does_not_change_data(client: TestClient, dataset: Dataset) -> None:
    """**既定は dry_run。** 確定前に前後の値を見せる（要件18）。"""
    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": 15},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["delta_seconds"] == 900
    assert body["affected"]["stop_times"] == len(before)
    assert body["preview"][0]["arrival_time"]["before"] == "07:00:00"
    assert body["preview"][0]["arrival_time"]["after"] == "07:15:00"

    # データは変わっていない
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == [item["arrival_time"] for item in before]


def test_shift_crossing_midnight_keeps_over_24h_notation(
    client: TestClient, dataset: Dataset
) -> None:
    """**24:00 を跨ぐシフトが正しい**（M6 の受入条件）。

    T2 は 24:50 / 25:00 / 25:30 の深夜便。60 分ずらすと 25:50 / 26:00 / 26:30
    になる。TIME 型や文字列を経由する実装ではここが壊れる。
    """
    trip = get_trip(client, dataset, "T2")
    before = [item["arrival_time"] for item in stop_times_of(client, dataset, trip["pk"])]
    assert before == ["24:50:00", "25:00:00", "25:30:00"]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": 60, "dry_run": False},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is True

    after = [item["arrival_time"] for item in stop_times_of(client, dataset, trip["pk"])]
    assert after == ["25:50:00", "26:00:00", "26:30:00"]


def test_shift_into_over_24h_range_warns(client: TestClient, dataset: Dataset) -> None:
    """23:50 の便を 20 分ずらすと 24:10 になる。**警告を出す**（直感に反するため）。"""
    trip = get_trip(client, dataset, "T1")
    times = stop_times_of(client, dataset, trip["pk"])
    last = times[-1]
    patched = client.patch(
        url(dataset, f"stop-times/{last['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "23:50:00",
            "departure_time": "23:50:00",
        },
    )
    assert patched.status_code == 200, patched.text

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": patched.json()["version"], "delta_minutes": 20},
    ).json()

    codes = {item["code"] for item in body["warnings"]}
    assert "CROSSES_MIDNIGHT" in codes
    assert body["preview"][-1]["arrival_time"]["after"] == "24:10:00"


def test_negative_shift_below_zero_is_rejected_before_applying(
    client: TestClient, dataset: Dataset
) -> None:
    """**負の時刻になる場合は適用前に 422**（設計書 H-5）。

    DB の `CHECK >= 0` に到達させない。到達させるとエラー内容から
    「どの停車が問題か」が分からない。
    """
    trip = get_trip(client, dataset, "T1")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": -600, "dry_run": False},
    )

    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert details["violations"]
    assert "stop_sequence" in details["violations"][0]

    # 適用されていない
    assert stop_times_of(client, dataset, trip["pk"])[0]["arrival_time"] == "07:00:00"


def test_shift_bumps_trip_version(client: TestClient, dataset: Dataset) -> None:
    """停車列が変わったことを親 Trip の version で伝える。"""
    trip = get_trip(client, dataset, "T1")

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": 5, "dry_run": False},
    ).json()

    assert body["trip_version"] == trip["version"] + 1
    # 同じ version でもう一度は 409
    again = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": 5, "dry_run": False},
    )
    assert again.status_code == 409


def test_shift_zero_is_rejected(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_seconds": 0},
    )

    assert response.status_code == 422


def test_shift_accepts_seconds(client: TestClient, dataset: Dataset) -> None:
    """分単位が基本だが**秒単位のずれを直したい実務がある**（API 設計 6-3）。"""
    trip = get_trip(client, dataset, "T1")

    body = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_seconds": 30, "dry_run": False},
    ).json()

    assert body["delta_seconds"] == 30
    assert stop_times_of(client, dataset, trip["pk"])[0]["arrival_time"] == "07:00:30"


def test_shift_rejects_both_units(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_seconds": 60, "delta_minutes": 1},
    )

    assert response.status_code == 422


def test_shift_after_stop_sequence_moves_only_later_stops(
    client: TestClient, dataset: Dataset
) -> None:
    """停車 1 件を直したとき、**それより後ろだけ**を同じ差でずらせる。"""
    trip = get_trip(client, dataset, "T2")
    before = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in before] == ["24:50:00", "25:00:00", "25:30:00"]
    first_sequence = before[0]["stop_sequence"]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={
            "version": trip["version"],
            "delta_minutes": 5,
            "after_stop_sequence": first_sequence,
            "dry_run": False,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["affected"]["stop_times"] == 2
    # 便の途中からのシフトでは frequencies を動かさない
    assert body["affected"]["frequencies"] == 0
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == ["24:50:00", "25:05:00", "25:35:00"]

    def seconds(value: str) -> int:
        hours, minutes, secs = (int(part) for part in value.split(":"))
        return hours * 3600 + minutes * 60 + secs

    # 出発も同じ差でずれる（停車時間が保たれる）。先頭は触らない
    assert after[0]["departure_time"] == before[0]["departure_time"]
    for old_row, new_row in zip(before[1:], after[1:], strict=True):
        assert seconds(new_row["departure_time"]) - seconds(old_row["departure_time"]) == 300


def test_shift_after_last_stop_is_rejected(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")
    last = stop_times_of(client, dataset, trip["pk"])[-1]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={
            "version": trip["version"],
            "delta_minutes": 5,
            "after_stop_sequence": last["stop_sequence"],
        },
    )

    assert response.status_code == 422


# =============================================================================
# 停車列の全置換（API 設計 6-4）
# =============================================================================
def test_replace_stop_times_renumbers_sequences(client: TestClient, dataset: Dataset) -> None:
    """**`stop_sequence` は配列順から 1 起点で採番する**（API 設計 6-4）。"""
    trip = get_trip(client, dataset, "T1")
    stops = client.get(url(dataset, "stops"), params={"sort": "stop_id"}).json()["items"]

    response = client.put(
        url(dataset, f"trips/{trip['pk']}/stop-times"),
        json={
            "version": trip["version"],
            "stop_times": [
                {
                    "stop_pk": stops[1]["pk"],
                    "arrival_time": "08:00:00",
                    "departure_time": "08:00:00",
                },
                {
                    "stop_pk": stops[0]["pk"],
                    "arrival_time": "08:10:00",
                    "departure_time": "08:10:00",
                },
            ],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stop_times"] == 2

    rows = stop_times_of(client, dataset, trip["pk"])
    assert [item["stop_sequence"] for item in rows] == [1, 2]
    assert rows[0]["stop_id"]["pk"] == stops[1]["pk"]
    assert rows[0]["arrival_time"] == "08:00:00"


def test_replace_rejects_time_reversal_between_stops(client: TestClient, dataset: Dataset) -> None:
    """全置換でも停車順に沿った時刻を保存できる（要件18）。"""
    trip = get_trip(client, dataset, "T1")
    stops = client.get(url(dataset, "stops"), params={"sort": "stop_id"}).json()["items"]

    response = client.put(
        url(dataset, f"trips/{trip['pk']}/stop-times"),
        json={
            "version": trip["version"],
            "stop_times": [
                {
                    "stop_pk": stops[0]["pk"],
                    "arrival_time": "10:10:00",
                    "departure_time": "10:10:00",
                },
                {
                    "stop_pk": stops[1]["pk"],
                    "arrival_time": "09:00:00",
                    "departure_time": "09:00:00",
                },
            ],
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "arrival_time"
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == ["07:00:00", "07:05:00", "07:12:00"]


def test_replace_rejects_departure_before_arrival(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")
    stops = client.get(url(dataset, "stops"), params={"sort": "stop_id"}).json()["items"]

    response = client.put(
        url(dataset, f"trips/{trip['pk']}/stop-times"),
        json={
            "version": trip["version"],
            "stop_times": [
                {
                    "stop_pk": stops[0]["pk"],
                    "arrival_time": "08:10:00",
                    "departure_time": "08:00:00",
                },
            ],
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "departure_time"


def test_shift_after_stop_sequence_rejects_boundary_reversal(
    client: TestClient, dataset: Dataset
) -> None:
    """途中から後ろだけをシフトして境界の時刻が逆転する操作を拒否する。"""
    trip = get_trip(client, dataset, "T2")
    before = stop_times_of(client, dataset, trip["pk"])
    first_sequence = before[0]["stop_sequence"]

    response = client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={
            "version": trip["version"],
            "delta_minutes": -15,
            "after_stop_sequence": first_sequence,
            "dry_run": False,
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "delta_seconds"
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == [item["arrival_time"] for item in before]


def test_replace_rejects_stop_from_other_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """別 Dataset の停留所を指定できない（要件5）。"""
    other = Dataset(project_id=dataset.project_id, name="別", source_type="upload", status="ready")
    db_session.add(other)
    db_session.commit()

    trip = get_trip(client, dataset, "T1")
    foreign_stop = client.post(
        f"/api/datasets/{other.id}/stops",
        json={
            "stop_id": "S_OTHER",
            "stop_name": "別データセット",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    ).json()

    response = client.put(
        url(dataset, f"trips/{trip['pk']}/stop-times"),
        json={
            "version": trip["version"],
            "stop_times": [{"stop_pk": foreign_stop["pk"], "arrival_time": "08:00:00"}],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "stop_pk"


def test_replace_rejects_empty_list(client: TestClient, dataset: Dataset) -> None:
    trip = get_trip(client, dataset, "T1")

    response = client.put(
        url(dataset, f"trips/{trip['pk']}/stop-times"),
        json={"version": trip["version"], "stop_times": []},
    )

    assert response.status_code == 422


# =============================================================================
# 停留所の位置更新（要件19）
# =============================================================================
def test_update_stop_location(client: TestClient, dataset: Dataset) -> None:
    """地図ドラッグ用。全属性を送らずに位置だけ変える。"""
    stop = client.get(url(dataset, "stops"), params={"stop_id": "S1"}).json()["items"][0]

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}/location"),
        json={"version": stop["version"], "stop_lat": 35.6900, "stop_lon": 139.7700},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stop_lat"] == pytest.approx(35.6900)
    assert body["version"] == stop["version"] + 1


def test_update_stop_location_validates_range(client: TestClient, dataset: Dataset) -> None:
    stop = client.get(url(dataset, "stops"), params={"stop_id": "S1"}).json()["items"][0]

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}/location"),
        json={"version": stop["version"], "stop_lat": 100, "stop_lon": 139.0},
    )

    assert response.status_code == 422


def test_geom_follows_location_update(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`geom` は生成列なので自動追従する（設計書 D-5）。"""
    stop = client.get(url(dataset, "stops"), params={"stop_id": "S1"}).json()["items"][0]

    client.patch(
        url(dataset, f"stops/{stop['pk']}/location"),
        json={"version": stop["version"], "stop_lat": 35.6900, "stop_lon": 139.7700},
    )

    row = db_session.execute(
        text("SELECT ST_Y(geom), ST_X(geom) FROM stops WHERE pk = :pk"), {"pk": stop["pk"]}
    ).one()

    assert row[0] == pytest.approx(35.6900)
    assert row[1] == pytest.approx(139.7700)


# =============================================================================
# 運行日の編集（要件24）
# =============================================================================
def service_pk(client: TestClient, dataset: Dataset) -> tuple[int, int]:
    body = client.get(url(dataset, "services")).json()["items"][0]
    return int(body["pk"]), int(body["version"])


def test_put_calendar_updates_weekdays(client: TestClient, dataset: Dataset) -> None:
    pk, version = service_pk(client, dataset)

    response = client.put(
        url(dataset, f"services/{pk}/calendar"),
        json={
            "version": version,
            "monday": 1,
            "tuesday": 1,
            "wednesday": 1,
            "thursday": 1,
            "friday": 1,
            "saturday": 1,
            "sunday": 0,
            "start_date": "20260401",
            "end_date": "20261231",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["calendar"]["saturday"] == 1
    assert body["calendar"]["end_date"] == "20261231"
    assert body["version"] == version + 1


def test_put_calendar_rejects_reversed_period(client: TestClient, dataset: Dataset) -> None:
    pk, version = service_pk(client, dataset)

    response = client.put(
        url(dataset, f"services/{pk}/calendar"),
        json={"version": version, "monday": 1, "start_date": "20261231", "end_date": "20260401"},
    )

    assert response.status_code == 422


def test_calendar_dates_are_upserted_in_bulk(client: TestClient, dataset: Dataset) -> None:
    """**祝日をまとめて除外する**のが実務の基本単位（API 設計 6-5）。"""
    pk, version = service_pk(client, dataset)

    response = client.post(
        url(dataset, f"services/{pk}/calendar-dates"),
        json={
            "version": version,
            "dates": [
                {"date": "20260503", "exception_type": 2},
                {"date": "20260504", "exception_type": 2},
                {"date": "20260505", "exception_type": 2},
            ],
        },
    )

    assert response.status_code == 200, response.text
    dates = {item["date"]: item["exception_type"] for item in response.json()["calendar_dates"]}
    assert dates["20260503"] == 2
    assert dates["20260505"] == 2


def test_calendar_date_upsert_overwrites_exception_type(
    client: TestClient, dataset: Dataset
) -> None:
    pk, version = service_pk(client, dataset)

    first = client.post(
        url(dataset, f"services/{pk}/calendar-dates"),
        json={"version": version, "dates": [{"date": "20260601", "exception_type": 2}]},
    ).json()
    second = client.post(
        url(dataset, f"services/{pk}/calendar-dates"),
        json={"version": first["version"], "dates": [{"date": "20260601", "exception_type": 1}]},
    ).json()

    dates = {item["date"]: item["exception_type"] for item in second["calendar_dates"]}
    assert dates["20260601"] == 1


def test_delete_calendar_date(client: TestClient, dataset: Dataset) -> None:
    pk, version = service_pk(client, dataset)
    detail = client.get(url(dataset, f"services/{pk}/detail")).json()
    target = detail["calendar_dates"][0]["date"]

    response = client.delete(
        url(dataset, f"services/{pk}/calendar-dates/{target}"), params={"version": version}
    )

    assert response.status_code == 200
    remaining = {item["date"] for item in response.json()["calendar_dates"]}
    assert target not in remaining


def test_delete_calendar_requires_exception_dates(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """曜日設定を消して運行日が 0 になる操作は拒否する。"""
    pk, version = service_pk(client, dataset)
    db_session.execute(text("DELETE FROM calendar_dates WHERE service_pk = :pk"), {"pk": pk})
    db_session.commit()

    response = client.delete(url(dataset, f"services/{pk}/calendar"), params={"version": version})

    assert response.status_code == 422


def test_delete_calendar_keeps_exception_dates(client: TestClient, dataset: Dataset) -> None:
    """calendar を消しても例外日は残る（「特定日だけ運行」の形 / 設計書 D-7）。"""
    pk, version = service_pk(client, dataset)

    response = client.delete(url(dataset, f"services/{pk}/calendar"), params={"version": version})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["calendar"] is None
    assert body["calendar_dates"]
    assert body["source"] == "calendar_dates"


def test_calendar_edit_rejects_stale_version(client: TestClient, dataset: Dataset) -> None:
    pk, version = service_pk(client, dataset)

    response = client.post(
        url(dataset, f"services/{pk}/calendar-dates"),
        json={"version": version + 3, "dates": [{"date": "20260701", "exception_type": 2}]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_effective_dates_reflect_calendar_edit(client: TestClient, dataset: Dataset) -> None:
    """編集の結果が運行日の展開に反映されること（要件24 の目的）。"""
    pk, version = service_pk(client, dataset)

    # 土曜も運行にする
    updated = client.put(
        url(dataset, f"services/{pk}/calendar"),
        json={
            "version": version,
            "monday": 1,
            "tuesday": 1,
            "wednesday": 1,
            "thursday": 1,
            "friday": 1,
            "saturday": 1,
            "sunday": 0,
            "start_date": "20260401",
            "end_date": "20260930",
        },
    ).json()
    assert updated["calendar"]["saturday"] == 1

    body = client.get(
        url(dataset, f"services/{pk}/effective-dates"),
        params={"from": "20260406", "to": "20260412"},
    ).json()

    # 2026-04-11 は土曜。運行日に含まれる
    assert "20260411" in body["dates"]


def test_viewer_cannot_edit_trips_or_calendar(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    login_as(db_client, db_session, username="viewer_trip", role="viewer")
    trip = get_trip(db_client, dataset, "T1")

    copy = db_client.post(
        url(dataset, f"trips/{trip['pk']}/copy"), json={"version": trip["version"]}
    )
    shift = db_client.post(
        url(dataset, f"trips/{trip['pk']}/time-shift"),
        json={"version": trip["version"], "delta_minutes": 10},
    )

    assert copy.status_code == 403
    assert shift.status_code == 403


# =============================================================================
# 停車 1 件の時刻編集＋後続シフト（単一 API・競合検出）
# =============================================================================
def test_update_stop_time_combined_shifts_following_and_bumps_version_once(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    from sqlalchemy import text

    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    first = before[0]
    audit_before = db_session.execute(
        text(
            "SELECT count(*) FROM audit_logs WHERE dataset_id = :ds AND entity_type = 'stop_times'"
        ),
        {"ds": dataset.id},
    ).scalar_one()

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{first['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:00:00",
            "departure_time": "07:05:00",
            "shift_following": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trip_version"] == trip["version"] + 1
    assert body["delta_seconds"] == 300
    assert body["shifted_stop_times"] == 2
    assert body["stop_time"]["arrival_time"] == "07:00:00"
    assert body["stop_time"]["departure_time"] == "07:05:00"

    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == [
        "07:00:00",
        "07:10:00",
        "07:17:00",
    ]
    assert [item["departure_time"] for item in after] == [
        "07:05:00",
        "07:10:00",
        "07:17:00",
    ]

    refreshed = get_trip(client, dataset, "T1")
    assert refreshed["version"] == trip["version"] + 1
    audit_after = db_session.execute(
        text(
            "SELECT count(*) FROM audit_logs WHERE dataset_id = :ds AND entity_type = 'stop_times'"
        ),
        {"ds": dataset.id},
    ).scalar_one()
    assert audit_after == audit_before + 1


def test_update_stop_time_without_following_only_updates_target(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    second = before[1]

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{second['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:06:00",
            "departure_time": "07:06:00",
            "shift_following": False,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shifted_stop_times"] == 0
    assert body["delta_seconds"] == 0
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == ["07:00:00", "07:06:00", "07:12:00"]


def test_update_stop_time_second_save_with_same_version_is_409(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T1")
    first = stop_times_of(client, dataset, trip["pk"])[0]
    payload = {
        "version": trip["version"],
        "arrival_time": "07:01:00",
        "departure_time": "07:01:00",
        "shift_following": False,
    }
    ok = client.patch(url(dataset, f"trips/{trip['pk']}/stop-times/{first['pk']}"), json=payload)
    assert ok.status_code == 200, ok.text

    conflict = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{first['pk']}"), json=payload
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "VERSION_CONFLICT"
    # 上書きされない
    assert stop_times_of(client, dataset, trip["pk"])[0]["arrival_time"] == "07:01:00"


def test_update_stop_time_rejects_following_when_original_time_is_blank(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    from sqlalchemy import text

    trip = get_trip(client, dataset, "T1")
    rows = stop_times_of(client, dataset, trip["pk"])
    target = rows[1]
    # 元の到着・出発の片側だけ空欄にする
    db_session.execute(
        text("UPDATE stop_times SET arrival_time = NULL, departure_time = NULL WHERE pk = :pk"),
        {"pk": target["pk"]},
    )
    db_session.commit()

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "08:00:00",
            "departure_time": "08:00:00",
            "shift_following": True,
        },
    )

    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert details["field"] == "shift_following"
    assert details["reason"] == "MISSING_ORIGINAL_TIME"
    # 後続も対象も変わらず、version も進まない
    after = stop_times_of(client, dataset, trip["pk"])
    assert not after[1]["arrival_time"]
    assert after[2]["arrival_time"] == "07:12:00"
    assert get_trip(client, dataset, "T1")["version"] == trip["version"]

    # 停車単体の時刻補完（shift_following=False）は許可する。
    # 前後の停車（07:00 と 07:12）の間の時刻にする
    fixed = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:06:00",
            "departure_time": "07:06:00",
            "shift_following": False,
        },
    )
    assert fixed.status_code == 200, fixed.text
    after = stop_times_of(client, dataset, trip["pk"])
    assert after[1]["arrival_time"] == "07:06:00"
    assert after[2]["arrival_time"] == "07:12:00"
    assert fixed.json()["trip_version"] == trip["version"] + 1


def test_update_stop_time_rejects_reversal_with_adjacent_stops(
    client: TestClient, dataset: Dataset
) -> None:
    """Trip Editor の 1 停車更新でも、前後の停車との時刻逆転を拒否する。"""
    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    second = before[1]

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{second['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "06:50:00",
            "departure_time": "06:55:00",
            "shift_following": False,
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "arrival_time"
    after = stop_times_of(client, dataset, trip["pk"])
    assert after[1]["arrival_time"] == before[1]["arrival_time"]
    assert get_trip(client, dataset, "T1")["version"] == trip["version"]


def test_update_stop_time_rejects_following_with_one_sided_blank(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    from sqlalchemy import text

    trip = get_trip(client, dataset, "T1")
    target = stop_times_of(client, dataset, trip["pk"])[0]
    db_session.execute(
        text("UPDATE stop_times SET departure_time = NULL WHERE pk = :pk"), {"pk": target["pk"]}
    )
    db_session.commit()

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "08:00:00",
            "departure_time": "08:05:00",
            "shift_following": True,
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "MISSING_ORIGINAL_TIME"


def test_update_stop_time_treats_00_00_00_as_a_value_not_blank(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T1")
    target = stop_times_of(client, dataset, trip["pk"])[0]

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "00:00:00",
            "departure_time": "00:00:00",
            "shift_following": False,
        },
    )
    assert response.status_code == 200, response.text
    after = stop_times_of(client, dataset, trip["pk"])
    assert after[0]["arrival_time"] == "00:00:00"
    assert after[0]["departure_time"] == "00:00:00"
    assert after[1]["arrival_time"] == "07:05:00"


def test_update_stop_time_rejects_following_into_negative_without_partial_save(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    from sqlalchemy import text

    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    target = before[1]
    # 後続が対象より早い（非単調）データで、後続が負になる変更を作る
    db_session.execute(
        text("UPDATE stop_times SET arrival_time = 21600, departure_time = 21600 WHERE pk = :pk"),
        {"pk": before[2]["pk"]},
    )
    db_session.commit()
    audit_before = db_session.execute(
        text(
            "SELECT count(*) FROM audit_logs WHERE dataset_id = :ds AND entity_type = 'stop_times'"
        ),
        {"ds": dataset.id},
    ).scalar_one()

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "00:00:00",
            "departure_time": "00:00:00",
            "shift_following": True,
        },
    )
    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert details["violations"]
    assert details["violations"][0]["stop_sequence"] == 3

    after = stop_times_of(client, dataset, trip["pk"])
    assert after[1]["arrival_time"] == before[1]["arrival_time"]
    assert after[2]["arrival_time"] == "06:00:00"
    assert get_trip(client, dataset, "T1")["version"] == trip["version"]
    audit_after = db_session.execute(
        text(
            "SELECT count(*) FROM audit_logs WHERE dataset_id = :ds AND entity_type = 'stop_times'"
        ),
        {"ds": dataset.id},
    ).scalar_one()
    assert audit_after == audit_before


def test_update_stop_time_is_atomic_when_audit_fails(
    client: TestClient, dataset: Dataset, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    from app.services import audit_service

    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    target = before[0]
    audit_before = db_session.execute(
        text("SELECT count(*) FROM audit_logs WHERE dataset_id = :ds"), {"ds": dataset.id}
    ).scalar_one()

    def fail_audit(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit write failure")

    monkeypatch.setattr(audit_service, "record", fail_audit)

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:01:00",
            "departure_time": "07:02:00",
            "shift_following": True,
        },
    )
    assert response.status_code == 500

    db_session.expire_all()
    after = stop_times_of(client, dataset, trip["pk"])
    assert [item["arrival_time"] for item in after] == [item["arrival_time"] for item in before]
    assert get_trip(client, dataset, "T1")["version"] == trip["version"]
    audit_after = db_session.execute(
        text("SELECT count(*) FROM audit_logs WHERE dataset_id = :ds"), {"ds": dataset.id}
    ).scalar_one()
    assert audit_after == audit_before


def test_update_stop_time_handles_last_stop_and_24h_plus(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T2")
    before = stop_times_of(client, dataset, trip["pk"])
    last = before[-1]

    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{last['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "25:35:00",
            "departure_time": "25:40:00",
            "shift_following": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["shifted_stop_times"] == 0
    assert body["stop_time"]["arrival_time"] == "25:35:00"
    after = stop_times_of(client, dataset, trip["pk"])
    assert after[-1]["departure_time"] == "25:40:00"
    assert [item["arrival_time"] for item in after[:-1]] == [
        item["arrival_time"] for item in before[:-1]
    ]


def test_update_stop_time_keeps_dwell_when_both_times_are_edited(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T1")
    before = stop_times_of(client, dataset, trip["pk"])
    # 2 番目: 07:05 / 07:05。到着 07:06・出発 07:08（停車 2 分）に直すと
    # 後続は出発の差 +3 分 = 07:15
    second = before[1]
    response = client.patch(
        url(dataset, f"trips/{trip['pk']}/stop-times/{second['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:06:00",
            "departure_time": "07:08:00",
            "shift_following": True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["delta_seconds"] == 180
    after = stop_times_of(client, dataset, trip["pk"])
    assert after[1]["arrival_time"] == "07:06:00"
    assert after[1]["departure_time"] == "07:08:00"
    assert after[2]["arrival_time"] == "07:15:00"
    assert after[2]["departure_time"] == "07:15:00"


def test_generic_stop_time_patch_requires_version_and_bumps_parent(
    client: TestClient, dataset: Dataset
) -> None:
    trip = get_trip(client, dataset, "T1")
    target = stop_times_of(client, dataset, trip["pk"])[0]

    missing = client.patch(
        url(dataset, f"stop-times/{target['pk']}"),
        json={"arrival_time": "07:01:00", "departure_time": "07:01:00"},
    )
    assert missing.status_code == 422

    updated = client.patch(
        url(dataset, f"stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:01:00",
            "departure_time": "07:01:00",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == trip["version"] + 1
    assert get_trip(client, dataset, "T1")["version"] == trip["version"] + 1

    second = stop_times_of(client, dataset, trip["pk"])[1]
    stale = client.patch(
        url(dataset, f"stop-times/{second['pk']}"),
        json={"version": trip["version"], "arrival_time": "07:06:00"},
    )
    assert stale.status_code == 409


def test_generic_stop_time_create_and_delete_bump_parent_version(
    client: TestClient, dataset: Dataset
) -> None:
    from tests.test_gtfs_write_api import find_stop

    trip = get_trip(client, dataset, "T1")
    stop = find_stop(client, dataset, "S1")
    payload = {
        "version": trip["version"],
        "trip_id_pk": trip["pk"],
        "stop_id_pk": stop["pk"],
        "stop_sequence": 100,
    }
    missing = client.post(
        url(dataset, "stop-times"),
        json={k: v for k, v in payload.items() if k != "version"},
    )
    assert missing.status_code == 422

    created = client.post(url(dataset, "stop-times"), json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["version"] == trip["version"] + 1
    assert get_trip(client, dataset, "T1")["version"] == trip["version"] + 1

    stop_time = created.json()
    deleted = client.delete(
        url(dataset, f"stop-times/{stop_time['pk']}"), params={"version": trip["version"] + 1}
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["trip_version"] == trip["version"] + 2
    assert get_trip(client, dataset, "T1")["version"] == trip["version"] + 2
