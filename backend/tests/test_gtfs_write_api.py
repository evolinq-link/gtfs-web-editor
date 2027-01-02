"""GTFS テーブル編集 API のテスト（API 設計 6-1 / 1-7 / 1-8）。

**M6 の受入条件を直接検証する。**
  - 参照されている Stop の削除が拒否される（要件16）
  - 同時編集で 409 VERSION_CONFLICT になり、現在値が返る
  - すべての書き込みが `audit_logs` に残る（要件26）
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
from app.models import AuditLog, Dataset
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="編集 API")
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
    login_as(db_client, db_session, username="editor_m6", role="editor")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def find_stop(client: TestClient, dataset: Dataset, stop_id: str) -> dict[str, Any]:
    body = client.get(url(dataset, "stops"), params={"stop_id": stop_id}).json()
    assert body["items"], f"{stop_id} が見つからない"
    return body["items"][0]


def audit_count(session: Session, dataset: Dataset, action: str) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.dataset_id == dataset.id, AuditLog.action == action)
        )
        or 0
    )


# =============================================================================
# 更新（楽観ロック）
# =============================================================================
def test_update_changes_value_and_bumps_version(client: TestClient, dataset: Dataset) -> None:
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_name": "市役所前（北口）"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stop_name"] == "市役所前（北口）"
    assert body["version"] == stop["version"] + 1


def test_update_without_version_is_422(client: TestClient, dataset: Dataset) -> None:
    """**version 欠落は 422**（API 設計 1-7）。黙って上書きしない。"""
    stop = find_stop(client, dataset, "S1")

    response = client.patch(url(dataset, f"stops/{stop['pk']}"), json={"stop_name": "X"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_stale_version_returns_409_with_current_row(client: TestClient, dataset: Dataset) -> None:
    """**同時編集で 409。現在のリソース全体を返す**（API 設計 1-7）。

    現在値を載せるのは、フロントが再取得なしに差分を見せられるようにするため。
    """
    stop = find_stop(client, dataset, "S1")
    first = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_name": "先に保存"},
    )
    assert first.status_code == 200

    # 古い version で再度更新（別の利用者が表示したままだった状況）
    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_name": "後から保存"},
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "VERSION_CONFLICT"
    assert error["details"]["expected_version"] == stop["version"]
    assert error["details"]["current_version"] == stop["version"] + 1
    assert error["details"]["current"]["stop_name"] == "先に保存"


def test_update_validates_type(client: TestClient, dataset: Dataset) -> None:
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_lat": "あ"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "stop_lat"


def test_update_validates_range(client: TestClient, dataset: Dataset) -> None:
    """緯度の範囲は spec が持つ（min/max）。"""
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_lat": 120},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_update_rejects_non_finite_float(client: TestClient, dataset: Dataset, value: str) -> None:
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "stop_lat": value},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "stop_lat"


def test_update_rejects_unknown_column(client: TestClient, dataset: Dataset) -> None:
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "nonexistent": "x"},
    )

    assert response.status_code == 422
    assert "unknown_columns" in response.json()["error"]["details"]


def test_stop_parent_rejects_self_and_preserves_row(client: TestClient, dataset: Dataset) -> None:
    stop = find_stop(client, dataset, "S1")
    path = url(dataset, f"stops/{stop['pk']}")

    response = client.patch(
        path, json={"version": stop["version"], "parent_station_pk": stop["pk"]}
    )

    assert response.status_code == 422
    current = client.get(path).json()
    assert current["parent_station"] == stop["parent_station"]
    assert current["version"] == stop["version"]


def test_calendar_update_rejects_inverted_range(client: TestClient, dataset: Dataset) -> None:
    calendar = client.get(url(dataset, "calendar")).json()["items"][0]
    path = url(dataset, f"calendar/{calendar['pk']}")

    response = client.patch(path, json={"end_date": "20000101"})

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "end_date"
    assert client.get(path).json()["end_date"] == calendar["end_date"]


def test_update_rejects_expanded_reference_form(client: TestClient, dataset: Dataset) -> None:
    """参照は展開形では更新させない（`parent_station` ではなく `parent_station_pk`）。"""
    stop = find_stop(client, dataset, "S1")

    response = client.patch(
        url(dataset, f"stops/{stop['pk']}"),
        json={"version": stop["version"], "parent_station": {"pk": 1}},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["use"] == "parent_station_pk"


def test_gtfs_time_is_parsed_on_write(client: TestClient, dataset: Dataset) -> None:
    """**24 時間超の時刻を書ける**（要件11）。

    文字列のまま書くと `arrival_time` が壊れる（DB は秒の整数）。
    """
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    rows = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"]
    # 途中の停車を 25:45 にすると次の停車（07:12）より後になるため末尾で確かめる
    target = rows[-1]

    response = client.patch(
        url(dataset, f"stop-times/{target['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "25:45:00",
            "departure_time": "25:46:00",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["arrival_time"] == "25:45:00"


def test_update_clears_raw_reference_when_resolved(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """未解決参照を直したら `raw_*` を消す（設計書 D-1 原則2）。

    残したままだと「壊れている」表示が直した後も消えない。
    """
    broken = Dataset(
        project_id=dataset.project_id, name="壊れた", source_type="upload", status="ready"
    )
    db_session.add(broken)
    db_session.flush()
    zip_path = build_zip("mini_feed_broken", tmp_path / "broken.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=broken.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, broken, result)
    db_session.commit()

    trips = client.get(f"/api/datasets/{broken.id}/trips").json()["items"]
    unresolved = next(item for item in trips if item["route_id"] is None)
    route_pk = client.get(f"/api/datasets/{broken.id}/routes").json()["items"][0]["pk"]

    response = client.patch(
        f"/api/datasets/{broken.id}/trips/{unresolved['pk']}",
        json={"version": unresolved["version"], "route_id_pk": route_pk},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route_id"]["pk"] == route_pk
    assert body["raw_route_id"] is None


# =============================================================================
# 作成
# =============================================================================
def test_create_row(client: TestClient, dataset: Dataset) -> None:
    response = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_NEW",
            "stop_name": "新設停留所",
            "stop_lat": 35.6820,
            "stop_lon": 139.7680,
            "location_type": 0,
        },
    )

    assert response.status_code == 201, response.text
    assert response.headers["Location"].endswith(f"/stops/{response.json()['pk']}")
    assert response.json()["stop_id"] == "S_NEW"


def test_create_requires_required_columns(client: TestClient, dataset: Dataset) -> None:
    """必須列の欠落は 422。**必須区分はプロファイル依存**（設計書 A-5-5）。"""
    response = client.post(url(dataset, "stops"), json={"stop_name": "名前だけ"})

    assert response.status_code == 422
    assert "missing_columns" in response.json()["error"]["details"]


def test_update_rejects_duplicate_gtfs_id_on_existing_rows(
    client: TestClient, dataset: Dataset
) -> None:
    """既存行の GTFS ID 変更でも Dataset 内の一意性を守る（要件7）。

    新規作成だけでなく更新でも重複を 409 DUPLICATE_GTFS_ID で拒否する。
    拒否された行の ID は変わらない。
    """
    trips = client.get(url(dataset, "trips"), params={"page_size": 100}).json()["items"]
    by_trip_id = {item["trip_id"]: item for item in trips}
    first, second = by_trip_id["T1"], by_trip_id["T2"]

    response = client.patch(
        url(dataset, f"trips/{first['pk']}"),
        json={"version": first["version"], "trip_id": second["trip_id"]},
    )

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "DUPLICATE_GTFS_ID"
    assert error["details"]["column"] == "trip_id"
    unchanged = client.get(url(dataset, f"trips/{first['pk']}")).json()
    assert unchanged["trip_id"] == "T1"

    # 他の GTFS ID 表でも同じ規則（stops）
    stops = client.get(url(dataset, "stops"), params={"page_size": 100}).json()["items"]
    by_stop_id = {item["stop_id"]: item for item in stops}
    stop_response = client.patch(
        url(dataset, f"stops/{by_stop_id['S1']['pk']}"),
        json={"version": by_stop_id["S1"]["version"], "stop_id": "S2"},
    )
    assert stop_response.status_code == 409, stop_response.text
    assert stop_response.json()["error"]["code"] == "DUPLICATE_GTFS_ID"

    # services も同様
    created = client.post(url(dataset, "services"), json={"service_id": "DUP_SERVICE"})
    assert created.status_code == 201, created.text
    service_response = client.patch(
        url(dataset, f"services/{created.json()['pk']}"),
        json={"version": created.json()["version"], "service_id": "WEEKDAY"},
    )
    assert service_response.status_code == 409, service_response.text
    assert service_response.json()["error"]["code"] == "DUPLICATE_GTFS_ID"


def test_create_rejects_duplicate_gtfs_id(client: TestClient, dataset: Dataset) -> None:
    """Dataset 内の GTFS ID は一意（要件7）。"""
    response = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S1",
            "stop_name": "重複",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_GTFS_ID"


def test_create_rejects_reference_from_other_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**別 Dataset の行を参照させない**（要件5）。

    FK は pk しか見ないため DB では防げない。API 側で確かめる。
    """
    other = Dataset(project_id=dataset.project_id, name="別", source_type="upload", status="ready")
    db_session.add(other)
    db_session.commit()

    stop_pk = find_stop(client, dataset, "S1")["pk"]

    response = client.post(
        f"/api/datasets/{other.id}/stops",
        json={
            "stop_id": "S_X",
            "stop_name": "他 Dataset の親を指す",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
            "parent_station_pk": stop_pk,
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "parent_station_pk"


def test_create_updates_row_count_cache(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """行数キャッシュを差分更新する（設計書 E-3）。"""
    before = client.get(url(dataset, "summary")).json()["row_counts"]["stops"]

    client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_CNT",
            "stop_name": "件数",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    )

    after = client.get(url(dataset, "summary")).json()["row_counts"]["stops"]
    assert after == before + 1


# =============================================================================
# stop_times の既定値（乗車・降車は「通常」）
# =============================================================================
def test_new_stop_time_defaults_pickup_and_dropoff_to_regular(
    client: TestClient, dataset: Dataset
) -> None:
    """**乗車・降車を省略したら「通常」（0）にする。**

    GTFS の仕様では空欄も 0 と同じ意味だが、値を明示しておくほうが Export や
    他の API から見たときに読みやすい。画面だけでなく API から直接作る場合も
    同じ規則にする。
    """
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    stop = find_stop(client, dataset, "S1")

    response = client.post(
        url(dataset, "stop-times"),
        json={
            "version": trip["version"],
            "trip_id_pk": trip["pk"],
            "stop_id_pk": stop["pk"],
            "stop_sequence": 100,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["pickup_type"] == 0
    assert response.json()["drop_off_type"] == 0


def test_new_stop_time_keeps_explicit_pickup_and_dropoff(
    client: TestClient, dataset: Dataset
) -> None:
    """明示した値は上書きしない（0 に揃えるのは省略したときだけ）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    stop = find_stop(client, dataset, "S1")

    response = client.post(
        url(dataset, "stop-times"),
        json={
            "version": trip["version"],
            "trip_id_pk": trip["pk"],
            "stop_id_pk": stop["pk"],
            "stop_sequence": 101,
            "pickup_type": 2,
            "drop_off_type": 3,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["pickup_type"] == 2
    assert response.json()["drop_off_type"] == 3


def test_new_stop_time_rejects_duplicate_and_reversed_sequence(
    client: TestClient, dataset: Dataset
) -> None:
    """同じ便の stop_sequence は重複させず、既存より小さい値で逆転させない。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    stop = find_stop(client, dataset, "S1")
    before = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"]
    sequences = [item["stop_sequence"] for item in before]
    assert sequences

    for invalid in (sequences[0], min(sequences) - 1 if min(sequences) > 0 else 0):
        response = client.post(
            url(dataset, "stop-times"),
            json={
                "version": trip["version"],
                "trip_id_pk": trip["pk"],
                "stop_id_pk": stop["pk"],
                "stop_sequence": invalid,
            },
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["details"]["field"] == "stop_sequence"

    after = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"]
    assert [item["stop_sequence"] for item in after] == sequences


def test_update_stop_time_rejects_sequence_change(client: TestClient, dataset: Dataset) -> None:
    """stop_sequence の変更は行編集で行わせない（並べ替えは専用画面の全置換）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    target = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][0]

    response = client.patch(
        url(dataset, f"stop-times/{target['pk']}"),
        json={"version": trip["version"], "stop_sequence": max(100, target["stop_sequence"] + 1)},
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "stop_sequence"
    current = client.get(url(dataset, f"stop-times/{target['pk']}")).json()
    assert current["stop_sequence"] == target["stop_sequence"]


# =============================================================================
# 削除と参照整合性（要件16）
# =============================================================================
def test_calendar_references_include_trips_using_the_service(
    client: TestClient, dataset: Dataset
) -> None:
    """calendar 行の削除確認に、その運行日を使う便を出す。

    calendar は services と pk を共有する。便は services を参照しているため、
    直接の参照だけを数えると「0 件」になり、便を残したまま曜日設定を消せて
    しまう。
    """
    calendar = client.get(url(dataset, "calendar")).json()["items"][0]
    assert calendar["service_id"]["service_id"] == "WEEKDAY"

    response = client.get(url(dataset, f"calendar/{calendar['pk']}/references"))

    assert response.status_code == 200, response.text
    body = response.json()
    by_table = {item["table"]: item for item in body["references"]}
    assert by_table["trips"]["count"] == 2
    assert by_table["trips"]["mode"] == "block"
    assert body["deletable"] is False

    blocked = client.delete(
        url(dataset, f"calendar/{calendar['pk']}"), params={"version": calendar["version"]}
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "REFERENCED"
    assert "trips" in blocked.json()["error"]["details"]["blocking"]


def test_references_endpoint_lists_dependents(client: TestClient, dataset: Dataset) -> None:
    stop = find_stop(client, dataset, "S1")

    response = client.get(url(dataset, f"stops/{stop['pk']}/references"))

    assert response.status_code == 200
    body = response.json()
    by_table = {item["table"]: item for item in body["references"]}
    assert by_table["stop_times"]["count"] > 0
    # stop_times は Stop 単位の cascade では消させない（API 設計 1-8）
    assert by_table["stop_times"]["cascade_allowed"] is False
    assert body["deletable"] is False


def test_delete_referenced_stop_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**参照されている Stop の削除が拒否される**（M6 の受入条件 / 要件16）。"""
    stop = find_stop(client, dataset, "S1")

    response = client.delete(
        url(dataset, f"stops/{stop['pk']}"), params={"version": stop["version"]}
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "REFERENCED"
    assert "stop_times" in error["details"]["blocking"]


def test_delete_referenced_stop_stays_rejected_even_with_cascade(
    client: TestClient, dataset: Dataset
) -> None:
    """`cascade=stop_times` でも消せない。

    便の停車列から 1 停留所だけ抜けると時刻表の意味が壊れるため、
    Trip を消すか Stop を残すかの判断を利用者に求める（API 設計 1-8）。
    """
    stop = find_stop(client, dataset, "S1")

    response = client.delete(
        url(dataset, f"stops/{stop['pk']}"),
        params={"version": stop["version"], "cascade": "stop_times"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REFERENCED"


def test_delete_unreferenced_row(client: TestClient, dataset: Dataset) -> None:
    created = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_DEL",
            "stop_name": "消す",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    ).json()

    response = client.delete(
        url(dataset, f"stops/{created['pk']}"), params={"version": created["version"]}
    )

    assert response.status_code == 200
    assert response.json()["deleted"]["stop_id"] == "S_DEL"
    assert client.get(url(dataset, f"stops/{created['pk']}")).status_code == 404


def test_delete_without_version_is_422(client: TestClient, dataset: Dataset) -> None:
    created = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_NOVER",
            "stop_name": "x",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    ).json()

    response = client.delete(url(dataset, f"stops/{created['pk']}"))

    assert response.status_code == 422


def test_delete_trip_cascades_owned_stop_times(client: TestClient, dataset: Dataset) -> None:
    """Trip は停車時刻を所有する（FK が CASCADE）。件数を必ず返す。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]
    stop_times = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()
    assert stop_times["items"]

    response = client.delete(
        url(dataset, f"trips/{trip['pk']}"), params={"version": trip["version"]}
    )

    assert response.status_code == 200, response.text
    assert response.json()["cascaded"]["stop_times"] == len(stop_times["items"])


def test_delete_route_requires_naming_trips(client: TestClient, dataset: Dataset) -> None:
    """Route を消すには trips を名指しする必要がある（RESTRICT）。

    連鎖削除の確認画面と結果には、便の下で一緒に消える stop_times の件数も
    含める（直接参照だけでは「何が消えるか」が足りない）。
    """
    route = client.get(url(dataset, "routes")).json()["items"][0]
    trips = client.get(url(dataset, "trips")).json()["items"]
    stop_time_count = sum(
        len(client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"])
        for trip in trips
    )

    references = client.get(url(dataset, f"routes/{route['pk']}/references")).json()
    by_table = {item["table"]: item for item in references["references"]}
    assert by_table["trips"]["downstream"]["stop_times"] == stop_time_count

    blocked = client.delete(
        url(dataset, f"routes/{route['pk']}"), params={"version": route["version"]}
    )
    assert blocked.status_code == 409
    assert "trips" in blocked.json()["error"]["details"]["blocking"]

    allowed = client.delete(
        url(dataset, f"routes/{route['pk']}"),
        params={"version": route["version"], "cascade": "trips,fare_rules,attributions"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["cascaded"]["trips"] > 0
    assert allowed.json()["cascaded"]["stop_times"] == stop_time_count


def test_delete_agency_with_cascade_removes_downstream_rows(
    client: TestClient, dataset: Dataset
) -> None:
    """事業者の連鎖削除は、選択した routes の下の trips / stop_times まで消す。

    画面は references の downstream を見て必要なテーブル名を cascade に含める。
    ここでは API から同じ名前を渡し、結果の件数と実データが一致することを見る。
    """
    agency = client.get(url(dataset, "agency")).json()["items"][0]
    references = client.get(url(dataset, f"agency/{agency['pk']}/references")).json()
    cascade_names: set[str] = set()
    for item in references["references"]:
        if item["count"] > 0 and item["mode"] == "block":
            cascade_names.add(item["table"])
            cascade_names.update(item["downstream"].keys())

    response = client.delete(
        url(dataset, f"agency/{agency['pk']}"),
        params={"version": agency["version"], "cascade": ",".join(sorted(cascade_names))},
    )

    assert response.status_code == 200, response.text
    cascaded = response.json()["cascaded"]
    assert cascaded["routes"] == 1
    assert cascaded["trips"] == 2
    assert cascaded["stop_times"] == 6


# =============================================================================
# 監査ログ（要件26）
# =============================================================================
def test_writes_are_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """**すべての書き込みを記録する。** 誰が何をしたか追えないと運用できない。"""
    created = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_AUD",
            "stop_name": "監査",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    ).json()
    client.patch(
        url(dataset, f"stops/{created['pk']}"),
        json={"version": created["version"], "stop_name": "監査（改）"},
    )
    client.delete(
        url(dataset, f"stops/{created['pk']}"), params={"version": created["version"] + 1}
    )

    db_session.expire_all()
    assert audit_count(db_session, dataset, "CREATE") >= 1
    assert audit_count(db_session, dataset, "UPDATE") >= 1
    assert audit_count(db_session, dataset, "DELETE") >= 1

    log = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.dataset_id == dataset.id, AuditLog.action == "UPDATE")
        .order_by(AuditLog.id.desc())
        .limit(1)
    ).first()
    assert log is not None
    assert log.entity_type == "stops"
    assert log.before_data is not None and log.after_data is not None
    assert log.before_data["stop_name"] == "監査"
    assert log.after_data["stop_name"] == "監査（改）"
    # Dataset 名のスナップショットを持つ（Dataset 削除後も読めるように）
    assert log.dataset_name_snapshot == dataset.name


# =============================================================================
# 権限と状態
# =============================================================================
def test_viewer_cannot_write(db_client: TestClient, db_session: Session, dataset: Dataset) -> None:
    login_as(db_client, db_session, username="viewer_m6", role="viewer")

    response = db_client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_V",
            "stop_name": "x",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    )

    assert response.status_code == 403
    assert response.json()["error"]["details"]["required_permission"] == "edit_gtfs"


def test_readonly_dataset_rejects_writes(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`is_readonly` は閲覧目的で取り込んだ Dataset を守る旗（要件12）。"""
    dataset.is_readonly = True
    db_session.commit()

    response = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "S_RO",
            "stop_name": "x",
            "stop_lat": 35.0,
            "stop_lon": 139.0,
            "location_type": 0,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_READONLY"


# =============================================================================
# 停車時刻の編集（要件18 / Trip Editor の行編集）
# =============================================================================
def test_update_stop_time_with_parent_version(client: TestClient, dataset: Dataset) -> None:
    """**親 Trip の version で守る。** `stop_times` は version 列を持たない。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop_time = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][0]

    response = client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"], "arrival_time": "07:01:00", "departure_time": "07:02:00"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["arrival_time"] == "07:01:00"
    assert body["departure_time"] == "07:02:00"


def test_update_stop_time_keeps_24h_plus(client: TestClient, dataset: Dataset) -> None:
    """24 時間超をそのまま保存できる（要件11）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T2"}).json()["items"][0]
    stop_time = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][-1]

    body = client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"], "arrival_time": "25:45:00", "departure_time": "26:00:00"},
    ).json()

    assert body["arrival_time"] == "25:45:00"
    assert body["departure_time"] == "26:00:00"


def test_update_stop_time_rejects_time_reversal_with_neighbors(
    client: TestClient, dataset: Dataset
) -> None:
    """便内の停車順で時刻が逆行する変更を保存時に拒否する（要件11 / 18）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    points = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"]
    second = points[1]

    # 前の停車（07:00）より前の到着
    before_previous = client.patch(
        url(dataset, f"stop-times/{second['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "06:50:00",
            "departure_time": "06:50:00",
        },
    )
    assert before_previous.status_code == 422, before_previous.text
    assert before_previous.json()["error"]["details"]["field"] == "arrival_time"
    assert (
        client.get(url(dataset, f"stop-times/{second['pk']}")).json()["arrival_time"] == "07:05:00"
    )

    # 次の停車（07:12）より後の出発
    after_next = client.patch(
        url(dataset, f"stop-times/{second['pk']}"),
        json={
            "version": trip["version"],
            "arrival_time": "07:06:00",
            "departure_time": "07:20:00",
        },
    )
    assert after_next.status_code == 422, after_next.text
    assert after_next.json()["error"]["details"]["field"] == "departure_time"
    unchanged = client.get(url(dataset, f"stop-times/{second['pk']}")).json()
    assert unchanged["departure_time"] == "07:05:00"


def test_create_stop_time_rejects_time_before_previous_stop(
    client: TestClient, dataset: Dataset
) -> None:
    """末尾に追加する停車も、直前の停車の出発より前の到着は保存できない。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop = find_stop(client, dataset, "S1")

    response = client.post(
        url(dataset, "stop-times"),
        json={
            "version": trip["version"],
            "trip_id_pk": trip["pk"],
            "stop_id_pk": stop["pk"],
            "stop_sequence": 100,
            "arrival_time": "07:00:00",
            "departure_time": "07:00:00",
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "arrival_time"
    after = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"]
    assert len(after) == 3


def test_update_stop_time_rejects_departure_before_arrival(
    client: TestClient, dataset: Dataset
) -> None:
    """**出発が到着より前の行を作らせない。**

    取り込みは原本を失わないために受け入れるが、画面で今入力した値なら
    その場で直せる。受け入れてから Validation で ERROR を出すのは親切でない。
    """
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop_time = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][0]

    response = client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"], "arrival_time": "07:10:00", "departure_time": "07:05:00"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "departure_time"

    # 拒否されたら値は変わっていない
    unchanged = client.get(url(dataset, f"stop-times/{stop_time['pk']}")).json()
    assert unchanged["arrival_time"] == stop_time["arrival_time"]


def test_partial_update_compares_with_stored_value(client: TestClient, dataset: Dataset) -> None:
    """片方だけ送った場合は**保存済みの値と比べる**（部分更新の落とし穴）。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop_time = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][1]

    # 保存済みは 07:05 / 07:05。到着だけを 07:30 にすると出発より後になる
    response = client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"], "arrival_time": "07:30:00"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["departure_time"] == "07:05:00"


def test_update_stop_time_rejects_stale_parent_version(
    client: TestClient, dataset: Dataset
) -> None:
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop_time = client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][0]

    response = client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"] + 9, "arrival_time": "07:01:00"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"


def test_viewer_cannot_update_stop_time(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    # 閲覧は viewer でもできる。編集だけが拒否されることを見る
    login_as(db_client, db_session, username="viewer_stop_times", role="viewer")
    trip = db_client.get(url(dataset, "trips"), params={"trip_id": "eq:T1"}).json()["items"][0]
    stop_time = db_client.get(url(dataset, f"trips/{trip['pk']}/stop-times")).json()["items"][0]

    response = db_client.patch(
        url(dataset, f"stop-times/{stop_time['pk']}"),
        json={"version": trip["version"], "arrival_time": "07:01:00"},
    )

    assert response.status_code == 403


# =============================================================================
# 派生データを壊す編集を塞ぐ（shape_points）
# =============================================================================
def test_shape_points_are_not_row_editable(client: TestClient, dataset: Dataset) -> None:
    """**表から点を直せない。** `shapes.geom` が追従しないため。

    1 点だけ書き換えると、地図が古い線を描いたまま `geom_stale` も立たない。
    点列は Shape Editor（`PUT /shapes/{pk}/points`）が扱い、そこは保存のたびに
    geom / 簡略化ジオメトリ / 全長を作り直す。
    """
    shape = client.get(url(dataset, "shapes")).json()["items"][0]
    point = client.get(url(dataset, f"shapes/{shape['pk']}/points")).json()["items"][0]

    response = client.patch(
        url(dataset, f"shape-points/{point['pk']}"),
        json={"version": shape["version"], "shape_pt_lat": 35.0},
    )

    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "USE_SHAPE_EDITOR"
    # 行き先を示す（行き止まりにしない）
    assert "Shape Editor" in body["message"]


def test_shape_points_cannot_be_created_or_deleted(client: TestClient, dataset: Dataset) -> None:
    shape = client.get(url(dataset, "shapes")).json()["items"][0]
    point = client.get(url(dataset, f"shapes/{shape['pk']}/points")).json()["items"][0]

    created = client.post(
        url(dataset, "shape-points"),
        json={
            "shape_id_pk": shape["pk"],
            "shape_pt_lat": 35.0,
            "shape_pt_lon": 139.0,
            "shape_pt_sequence": 99,
        },
    )
    deleted = client.delete(url(dataset, f"shape-points/{point['pk']}"))

    assert created.status_code == 409
    assert deleted.status_code == 409


def test_spec_marks_shape_points_as_not_editable(client: TestClient) -> None:
    """画面が編集ボタンを出さないよう spec で伝える。"""
    spec = client.get("/api/spec/tables/shape_points").json()

    assert spec["editable"] is False
    # 閲覧は妨げない（値の確認と CSV 書き出しに使う）
    assert spec["tier"] == "A"


def test_shape_editor_still_replaces_points(client: TestClient, dataset: Dataset) -> None:
    """**塞いだのは表からの編集だけ。** 専用の保存経路は動く。"""
    shape = client.get(url(dataset, "shapes")).json()["items"][0]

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
    assert response.json()["shape"]["point_count"] == 2


# =============================================================================
# ゼロから順番に作る（取り込む GTFS が無い場合の経路）
#
# 参照先が先に無いと行を作れないため、事業者 → 運行日 → 停留所 → 路線 → 便 の
# 順に作る。画面の「+ 新規」はこの API を呼ぶ。
# =============================================================================
def test_create_feed_from_scratch(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """空の Dataset から 1 路線 1 便を作れる。"""
    empty = Dataset(
        project_id=dataset.project_id, name="手入力", source_type="upload", status="created"
    )
    db_session.add(empty)
    db_session.commit()
    base = f"/api/datasets/{empty.id}"

    agency = client.post(
        f"{base}/agency",
        json={
            "agency_id": "A1",
            "agency_name": "テスト交通",
            "agency_url": "https://example.jp",
            "agency_timezone": "Asia/Tokyo",
            "agency_lang": "ja",
        },
    )
    assert agency.status_code == 201, agency.text

    # **`services` は `source` を入力させない。** 派生値なのでサーバが埋める
    service = client.post(f"{base}/services", json={"service_id": "WEEKDAY"})
    assert service.status_code == 201, service.text
    assert service.json()["source"] == "calendar"

    stop = client.post(
        f"{base}/stops",
        json={
            "stop_id": "S1",
            "stop_name": "起点",
            "stop_lat": 36.7,
            "stop_lon": 137.21,
            "location_type": 0,
        },
    )
    assert stop.status_code == 201, stop.text

    route = client.post(
        f"{base}/routes",
        json={
            "route_id": "R1",
            "agency_id_pk": agency.json()["pk"],
            "route_long_name": "試験線",
            "route_type": 3,
        },
    )
    assert route.status_code == 201, route.text

    trip = client.post(
        f"{base}/trips",
        json={
            "trip_id": "T1",
            "route_id_pk": route.json()["pk"],
            "service_id_pk": service.json()["pk"],
            "trip_headsign": "終点ゆき",
        },
    )
    assert trip.status_code == 201, trip.text
    assert trip.json()["route_id"]["route_id"] == "R1"
    assert trip.json()["service_id"]["service_id"] == "WEEKDAY"


def test_required_but_not_editable_column_is_not_demanded(
    client: TestClient, dataset: Dataset
) -> None:
    """**入力できない必須列を要求しない。**

    `services.source` は必須かつ `editable=False`。要求すると、その表は
    どうやっても作れなくなる（値は Service 層が埋める）。
    """
    response = client.post(url(dataset, "services"), json={"service_id": "NEW_SERVICE"})

    assert response.status_code == 201, response.text
    assert response.json()["source"] == "calendar"


def test_not_editable_column_is_rejected_when_given(client: TestClient, dataset: Dataset) -> None:
    """入力できない列を送ってきたら拒否する（黙って無視しない）。"""
    response = client.post(url(dataset, "services"), json={"service_id": "X1", "source": "both"})

    assert response.status_code == 422
    assert "source" in response.json()["error"]["message"]


def test_parent_reference_string_is_rejected_on_write(client: TestClient, dataset: Dataset) -> None:
    """**親テーブルへの参照に GTFS ID の文字列を渡させない。**

    以前は `service_pk`（bigint）へ文字列が渡り 500 になっていた。
    `<列名>_pk` を使うよう 422 で案内する。
    """
    response = client.post(url(dataset, "calendar"), json={"service_id": "WEEKDAY"})

    assert response.status_code == 422
    body = response.json()["error"]
    assert body["details"]["use"] == "service_id_pk"


def test_feed_info_allows_only_one_row(client: TestClient, dataset: Dataset) -> None:
    """**`feed_info` は 1 行だけ**（GTFS の仕様）。

    2 行あるとどちらが効くのか決まらず、Export でも 1 行しか書けない。
    画面は設定フォームにしているが、API から作る経路も同じ規則で守る。
    """
    payload = {
        "feed_publisher_name": "テスト",
        "feed_publisher_url": "https://example.jp",
        "feed_lang": "ja",
    }
    # 取り込み済みのフィードには既に 1 行ある
    response = client.post(url(dataset, "feed-info"), json=payload)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "ROW_EXISTS"


def test_spec_marks_feed_info_as_single_row(client: TestClient) -> None:
    """画面が「表ではなく設定フォーム」を選べるように spec で伝える。"""
    assert client.get("/api/spec/tables/feed_info").json()["single_row"] is True
    assert client.get("/api/spec/tables/stops").json()["single_row"] is False


def test_fare_with_decimal_price_can_be_created(client: TestClient, dataset: Dataset) -> None:
    """**NUMERIC 列を持つ行を作れること。**

    `fare_attributes.price` は NUMERIC なので、監査ログのスナップショットに
    `Decimal` が入る。JSONB へそのまま渡すと書き込みに失敗し、運賃の行編集が
    500 になっていた（実データで発見）。
    """
    agency = client.get(url(dataset, "agency")).json()["items"][0]

    created = client.post(
        url(dataset, "fare-attributes"),
        json={
            "fare_id": "F-NEW",
            "price": 250,
            "currency_type": "JPY",
            "payment_method": 0,
            "transfers": 0,
            "agency_id_pk": agency["pk"],
        },
    )

    assert created.status_code == 201, created.text
    # 監査ログにも残っている（金額は文字列で保つ）
    listed = client.get(url(dataset, "fare-attributes"), params={"fare_id": "eq:F-NEW"}).json()
    assert listed["items"][0]["price"] == "250"


def test_fare_list_shows_which_routes_use_it(client: TestClient, dataset: Dataset) -> None:
    """**運賃 ID だけでは何に効く運賃か分からない**（UI 設計 6-1）。

    `fare_rules` を辿って適用路線を出す。規則が無い運賃は「未設定」と分かる
    表示にする（均一運賃なら正常だが、対キロ運賃では入れ忘れである）。
    """
    rows = client.get(url(dataset, "fare-attributes")).json()["items"]

    labels = {row["fare_id"]: row["route_label"] for row in rows}
    assert labels, "運賃が 1 件も無い（フィクスチャの前提が崩れた）"
    for label in labels.values():
        assert label, "適用路線が空欄になっている"
