"""GTFS テーブル閲覧 API のテスト（API 設計 1-6 / 6-1〜6-4）。

**M4 の受入条件を直接検証する。**
  - Route 一覧 → Trip 一覧 → stop_times がページングで辿れる
  - `stop_times` の全件取得 API が存在しない（page を受け付けない）
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    """第4.0版のフィードを取り込んだ Dataset。"""
    project = make_project(db_session, name="閲覧 API")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        importer = GtfsImporter(
            db_session,
            dataset_id=ds.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        )
        result = importer.run()

    import_service.apply_import_result(db_session, ds, result)
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="viewer_m4", role="viewer")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


# =============================================================================
# 一覧の基本
# =============================================================================
def test_stops_list_returns_spec_columns(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 4
    assert body["has_more"] is False

    first = body["items"][0]
    # spec の列がそのまま入る
    for column in ("stop_id", "stop_name", "stop_lat", "stop_lon", "location_type"):
        assert column in first
    # 内部列も返す（UI が必要とする）
    assert "extra_fields" in first
    assert "version" in first
    assert isinstance(first["pk"], int)


def test_unknown_resource_is_404(client: TestClient, dataset: Dataset) -> None:
    """URL のリソース名は列挙で受ける。未知の名前は 404。"""
    response = client.get(url(dataset, "passwords"))

    assert response.status_code == 404


def test_dataset_subpaths_are_not_shadowed(client: TestClient, dataset: Dataset) -> None:
    """**固定パスが汎用ルートに食われていないこと。**

    `/api/datasets/{ds}/{resource}` は `summary` や `validation/latest` と
    同じ形なので、ルータの登録順を誤ると固定パスが 422 になる。
    順序が崩れたらここで落ちる（app/main.py のコメント参照）。
    """
    assert client.get(url(dataset, "summary")).status_code == 200
    assert client.get(url(dataset, "files")).status_code == 200
    # Validation はまだ実行していないので 404 が正しい（422 ではない）
    assert client.get(url(dataset, "validation/latest")).status_code == 404
    assert client.get(url(dataset, "validation/rules")).status_code == 200


def test_row_detail_expands_references(client: TestClient, dataset: Dataset) -> None:
    """参照は `{pk, gtfs_id, 表示名}` に展開される（API 設計 6-1）。"""
    stops = client.get(url(dataset, "stops"), params={"stop_id": "S1"}).json()
    pk = stops["items"][0]["pk"]

    response = client.get(url(dataset, f"stops/{pk}"))

    assert response.status_code == 200
    body = response.json()
    assert body["parent_station"]["stop_id"] == "ST"
    assert body["parent_station_pk"] == body["parent_station"]["pk"]


def test_reference_expansion_in_list(client: TestClient, dataset: Dataset) -> None:
    """一覧でも展開される（N+1 を作らないため）。"""
    response = client.get(url(dataset, "trips"))

    body = response.json()
    trip = next(item for item in body["items"] if item["trip_id"] == "T1")
    assert trip["route_id"]["route_id"] == "R1"
    assert trip["service_id"]["service_id"] == "WEEKDAY"
    assert trip["shape_id"]["shape_id"] == "SHP1"


def test_row_detail_404_for_other_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**別 Dataset の pk を指定しても見えないこと**（要件5）。"""
    other = Dataset(project_id=dataset.project_id, name="別", source_type="upload", status="ready")
    db_session.add(other)
    db_session.commit()

    pk = client.get(url(dataset, "stops")).json()["items"][0]["pk"]

    response = client.get(f"/api/datasets/{other.id}/stops/{pk}")

    assert response.status_code == 404


def test_readings_are_included(client: TestClient, dataset: Dataset) -> None:
    """読み仮名を同梱する（設計書 A-5-4）。

    別リクエストにすると全画面で N+1 になる。GTFS-JP では一覧に常に必要。
    """
    response = client.get(url(dataset, "stops"), params={"stop_id": "S1"})

    item = response.json()["items"][0]
    assert item["readings"]["stop_name"]["ja-Hrkt"]


def test_time_columns_are_returned_as_clock_text(client: TestClient, dataset: Dataset) -> None:
    """**24 時間超の時刻が読める形で返ること**（要件11 / API 設計 1-9）。

    DB は秒の整数なので、そのまま返すと利用者が読めない。
    """
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T2"}).json()["items"][0]
    response = client.get(url(dataset, f"trips/{trip['pk']}/stop-times"))

    times = [item["arrival_time"] for item in response.json()["items"]]
    assert times == ["24:50:00", "25:00:00", "25:30:00"]


def test_date_columns_are_returned_as_yyyymmdd(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "calendar"))

    item = response.json()["items"][0]
    assert item["start_date"] == "20260401"
    assert item["end_date"] == "20260930"


# =============================================================================
# ページング（API 設計 1-6）
# =============================================================================
def test_page_size_limits_items(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"page_size": 2})

    body = response.json()
    assert len(body["items"]) == 2
    assert body["has_more"] is True
    assert body["total"] == 4


def test_second_page_returns_remaining(client: TestClient, dataset: Dataset) -> None:
    first = client.get(url(dataset, "stops"), params={"page_size": 2, "page": 1}).json()
    second = client.get(url(dataset, "stops"), params={"page_size": 2, "page": 2}).json()

    assert second["has_more"] is False
    # 同じ行が 2 ページに現れないこと（tie-break が効いている）
    assert {item["pk"] for item in first["items"]}.isdisjoint(
        {item["pk"] for item in second["items"]}
    )


def test_page_beyond_last_is_empty(client: TestClient, dataset: Dataset) -> None:
    """範囲外のページはエラーではなく空。UI の「最後の行を削除した直後」で起きる。"""
    response = client.get(url(dataset, "stops"), params={"page": 99})

    body = response.json()
    assert body["items"] == []
    assert body["has_more"] is False


def test_page_size_over_maximum_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """上限を超える page_size は 422（API 設計 14章）。"""
    response = client.get(url(dataset, "stops"), params={"page_size": 5000})

    assert response.status_code == 422


def test_page_zero_is_rejected(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "stops"), params={"page": 0}).status_code == 422


# =============================================================================
# ソート
# =============================================================================
def test_sort_descending(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"sort": "-stop_id"})

    body = response.json()
    ids = [item["stop_id"] for item in body["items"]]
    assert ids == sorted(ids, reverse=True)
    assert body["sort"] == "-stop_id"


def test_sort_on_internal_column_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**spec に無い列では並び替えできない。**"""
    response = client.get(url(dataset, "stops"), params={"sort": "created_by"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert "sortable_columns" in body["error"]["details"]


def test_sort_on_unknown_column_is_rejected(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "stops"), params={"sort": "nope"}).status_code == 422


# =============================================================================
# フィルタ
# =============================================================================
def test_filter_equality(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"stop_id": "S1"})

    body = response.json()
    assert [item["stop_id"] for item in body["items"]] == ["S1"]


def test_filter_contains_is_case_insensitive(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"stop_name": "contains:役所"})

    assert response.status_code == 200
    assert response.json()["items"]


def test_filter_isnull(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"parent_station": "isnull:true"})

    body = response.json()
    assert all(item["parent_station"] is None for item in body["items"])


def test_filter_with_bad_operator_is_422(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"stop_lat": "contains:35"})

    assert response.status_code == 422
    assert response.json()["error"]["details"]["op"] == "contains"


def test_filter_by_reference_gtfs_id(client: TestClient, dataset: Dataset) -> None:
    """**参照列は GTFS ID で絞り込める。**

    `route_id=eq:R1` が `route_pk = 'R1'` になると型不一致で 500 になる
    （実フィードで踏んだ）。副問い合わせへ変換されていることを固定する。
    """
    response = client.get(url(dataset, "trips"), params={"route_id": "eq:R1"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"]
    assert all(item["route_id"]["route_id"] == "R1" for item in body["items"])


def test_filter_by_reference_pk_alias(client: TestClient, dataset: Dataset) -> None:
    """UI は pk を持っているので `route_id_pk` で絞り込める。"""
    route_pk = client.get(url(dataset, "routes")).json()["items"][0]["pk"]

    response = client.get(url(dataset, "trips"), params={"route_id_pk": f"eq:{route_pk}"})

    assert response.status_code == 200
    body = response.json()
    assert body["items"]
    assert all(item["route_id"]["pk"] == route_pk for item in body["items"])


def test_filter_by_reference_pk_alias_rejects_text(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "trips"), params={"route_id_pk": "eq:R1"})

    assert response.status_code == 422


def test_calendar_keyword_search_matches_id_and_year(client: TestClient, dataset: Dataset) -> None:
    for keyword in ("WEEK", "2026"):
        response = client.get(url(dataset, "calendar"), params={"q": keyword})
        assert response.status_code == 200, response.text
        assert response.json()["items"]
    response = client.get(url(dataset, "calendar"), params={"q": "日祝日"})
    assert response.status_code == 200, response.text


def test_keyword_search(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"q": "S1"})

    body = response.json()
    assert [item["stop_id"] for item in body["items"]] == ["S1"]


def test_filtered_total_is_measured_for_small_table(client: TestClient, dataset: Dataset) -> None:
    """小さいテーブルでは絞り込み後も件数を返す（API 設計 1-6）。"""
    response = client.get(url(dataset, "stops"), params={"stop_name": "contains:役所"})

    assert response.json()["total"] is not None


# =============================================================================
# fields（列の絞り込み）
# =============================================================================
def test_fields_limits_returned_columns(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stops"), params={"fields": "stop_id,stop_name"})

    item = response.json()["items"][0]
    assert "stop_lat" not in item
    assert item["stop_id"]
    assert item["stop_name"]
    # pk は常に返す（行の同定に必要）
    assert "pk" in item


# =============================================================================
# stop_times（API 設計 6-4）
# =============================================================================
def test_stop_times_rejects_page_parameter(client: TestClient, dataset: Dataset) -> None:
    """**全件取得の API を作らない**（要件36）。

    `page` を受け付けると深い OFFSET が表現でき、100万行を順に全部取る
    実装が書けてしまう。
    """
    response = client.get(url(dataset, "stop-times"), params={"page": 2})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_PAGINATION"


def test_stop_times_keyset_pagination(client: TestClient, dataset: Dataset) -> None:
    first = client.get(url(dataset, "stop-times"), params={"page_size": 2}).json()

    assert len(first["items"]) == 2
    assert first["has_more"] is True
    assert first["next_cursor"] == first["items"][-1]["pk"]

    second = client.get(
        url(dataset, "stop-times"), params={"page_size": 2, "after": first["next_cursor"]}
    ).json()

    assert {item["pk"] for item in second["items"]}.isdisjoint(
        {item["pk"] for item in first["items"]}
    )


def test_stop_times_cursor_reaches_the_end(client: TestClient, dataset: Dataset) -> None:
    """カーソルを辿り切ると `has_more` が false になり `next_cursor` が null。"""
    seen: set[int] = set()
    cursor: int | None = None

    for _ in range(10):
        params: dict[str, object] = {"page_size": 2}
        if cursor is not None:
            params["after"] = cursor
        body = client.get(url(dataset, "stop-times"), params=params).json()
        seen.update(item["pk"] for item in body["items"])
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break

    assert cursor is None
    assert len(seen) == 6


def test_trip_stop_times_are_ordered_by_sequence(client: TestClient, dataset: Dataset) -> None:
    trip = client.get(url(dataset, "trips"), params={"trip_id": "T1"}).json()["items"][0]

    response = client.get(url(dataset, f"trips/{trip['pk']}/stop-times"))

    sequences = [item["stop_sequence"] for item in response.json()["items"]]
    assert sequences == sorted(sequences)


def test_trip_stop_times_404_for_unknown_trip(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "trips/99999999/stop-times")).status_code == 404


def test_stop_times_expand_stop_reference(client: TestClient, dataset: Dataset) -> None:
    response = client.get(url(dataset, "stop-times"), params={"page_size": 1})

    item = response.json()["items"][0]
    assert item["stop_id"]["stop_id"]
    assert item["trip_pk"]


# =============================================================================
# shape_points
# =============================================================================
def test_shape_points_are_listed(client: TestClient, dataset: Dataset) -> None:
    shape = client.get(url(dataset, "shapes")).json()["items"][0]

    response = client.get(url(dataset, f"shapes/{shape['pk']}/points"))

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 3
    assert body["items"][0]["shape_pt_sequence"] == 1


def test_shapes_list_exposes_derived_columns(client: TestClient, dataset: Dataset) -> None:
    """`shapes` は内部テーブル。導出列（点数・距離）を返す。"""
    item = client.get(url(dataset, "shapes")).json()["items"][0]

    assert item["shape_id"] == "SHP1"
    assert item["point_count"] == 3
    assert item["total_distance_m"] > 0


# =============================================================================
# 壊れた参照（設計書 D-1 原則2）
# =============================================================================
def test_broken_reference_is_visible(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**参照が壊れた行を空欄で見せない。**

    `route` が null かつ `raw_route_id` に値がある状態が「壊れている」を意味する。
    """
    broken = Dataset(
        project_id=dataset.project_id, name="壊れた", source_type="upload", status="ready"
    )
    db_session.add(broken)
    db_session.flush()

    zip_path = build_zip("mini_feed_broken", tmp_path / "broken.zip")
    with SafeZipArchive(zip_path) as archive:
        importer = GtfsImporter(
            db_session,
            dataset_id=broken.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        )
        result = importer.run()
    import_service.apply_import_result(db_session, broken, result)
    db_session.commit()

    body = client.get(f"/api/datasets/{broken.id}/trips").json()

    unresolved = [item for item in body["items"] if item["route_id"] is None]
    assert unresolved, "未解決参照を持つ Trip が見つからない"
    assert unresolved[0]["raw_route_id"]


# =============================================================================
# 権限
# =============================================================================
def test_viewer_can_read(client: TestClient, dataset: Dataset) -> None:
    assert client.get(url(dataset, "routes")).status_code == 200


def test_anonymous_cannot_read(db_client: TestClient, dataset: Dataset) -> None:
    assert db_client.get(url(dataset, "routes")).status_code == 401


# =============================================================================
# 親テーブルへの参照（`stop_times.trip_id` / `shape_points.shape_id`）
#
# 従属テーブルは親を `parent_attr` で指しており登録簿の `references` に無い。
# それでも GTFS 上は参照列なので、**内部 pk を GTFS の ID として返してはいけない**
# し、GTFS の値で絞り込めなければならない（tables.parent_reference）。
# =============================================================================
def test_stop_times_expands_trip_reference(client: TestClient, dataset: Dataset) -> None:
    """`trip_id` は展開形。**内部 pk を GTFS ID として返さない。**"""
    row = client.get(url(dataset, "stop-times"), params={"page_size": 1}).json()["items"][0]

    assert isinstance(row["trip_id"], dict), row["trip_id"]
    assert row["trip_id"]["trip_id"] == "T1"
    # 表示名（trip_headsign）も添える。ID だけではどの便か分からない
    assert row["trip_id"]["trip_headsign"] == "中央病院（市役所経由）"
    assert row["trip_id"]["pk"] == row["trip_id_pk"]


def test_stop_times_filter_by_trip_gtfs_id(client: TestClient, dataset: Dataset) -> None:
    """**`trip_id=eq:T1` で絞り込める**（以前は bigint と varchar の比較で 500）。"""
    response = client.get(url(dataset, "stop-times"), params={"trip_id": "eq:T1"})

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 3
    assert {item["trip_id"]["trip_id"] for item in items} == {"T1"}


def test_stop_times_filter_by_trip_pk(client: TestClient, dataset: Dataset) -> None:
    """UI 向けの内部 pk 指定も同じように使える。"""
    trip = client.get(url(dataset, "trips"), params={"trip_id": "eq:T2"}).json()["items"][0]

    items = client.get(
        url(dataset, "stop-times"), params={"trip_id_pk": f"eq:{trip['pk']}"}
    ).json()["items"]

    assert len(items) == 3
    assert {item["trip_id"]["trip_id"] for item in items} == {"T2"}


def test_stop_times_filter_by_unknown_trip_is_empty(client: TestClient, dataset: Dataset) -> None:
    """存在しない便を指定したら 0 件。**エラーにしない**（絞り込みの結果である）。"""
    body = client.get(url(dataset, "stop-times"), params={"trip_id": "eq:NOPE"}).json()

    assert body["items"] == []


def test_stop_times_filter_by_stop_and_trip_together(client: TestClient, dataset: Dataset) -> None:
    """親への参照と通常の参照を同時に使える。"""
    body = client.get(
        url(dataset, "stop-times"), params={"trip_id": "eq:T1", "stop_id": "eq:S2"}
    ).json()

    assert len(body["items"]) == 1
    assert body["items"][0]["stop_sequence"] == 2


def test_shape_points_expand_and_filter(client: TestClient, dataset: Dataset) -> None:
    """`shape_points.shape_id` も同じ扱い。"""
    row = client.get(url(dataset, "shape-points"), params={"page_size": 1}).json()["items"][0]
    assert row["shape_id"]["shape_id"] == "SHP1"

    filtered = client.get(url(dataset, "shape-points"), params={"shape_id": "eq:SHP1"}).json()
    assert len(filtered["items"]) == 3


def test_calendar_dates_expand_and_filter(client: TestClient, dataset: Dataset) -> None:
    """`calendar_dates.service_id` も同じ扱い（親は services）。"""
    rows = client.get(url(dataset, "calendar-dates"), params={"page_size": 5}).json()["items"]
    assert rows[0]["service_id"]["service_id"] == "WEEKDAY"

    filtered = client.get(
        url(dataset, "calendar-dates"), params={"service_id": "eq:WEEKDAY"}
    ).json()
    assert len(filtered["items"]) == len(rows)


def test_trip_reference_filter_survives_keyset_paging(client: TestClient, dataset: Dataset) -> None:
    """絞り込みとカーソルページングを併用できる（巨大テーブルの実運用）。"""
    first = client.get(
        url(dataset, "stop-times"), params={"trip_id": "eq:T1", "page_size": 2}
    ).json()
    assert len(first["items"]) == 2
    assert first["has_more"] is True

    second = client.get(
        url(dataset, "stop-times"),
        params={"trip_id": "eq:T1", "page_size": 2, "after": first["next_cursor"]},
    ).json()
    assert len(second["items"]) == 1
    assert second["has_more"] is False


# =============================================================================
# 形状の一覧に「利用路線」を出す（UI 設計 6-1）
#
# `SHP0001` を見ても何の経路か分からない。代表の路線名と使用便数を添える。
# =============================================================================
def test_shapes_list_shows_route_label(client: TestClient, dataset: Dataset) -> None:
    row = client.get(url(dataset, "shapes")).json()["items"][0]

    # fixture は 1 ルート（R1: 短い名前 15 / 長い名前 市内循環線）の 2 便が
    # 同じ形状を使う。**短い名前を優先する**（一覧の幅に収まる）
    assert row["route_label"] == "15"
    assert row["trip_count"] == 2


def test_shapes_list_summarises_multiple_routes(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """複数路線で使われていることを隠さない（**代表 1 件＋件数**）。"""
    from app.models.gtfs.core import Route, Trip

    shape_pk = client.get(url(dataset, "shapes")).json()["items"][0]["pk"]
    service_pk = db_session.execute(
        text("SELECT pk FROM services WHERE dataset_id = :ds LIMIT 1"), {"ds": dataset.id}
    ).scalar_one()
    agency_pk = db_session.execute(
        text("SELECT pk FROM agency WHERE dataset_id = :ds LIMIT 1"), {"ds": dataset.id}
    ).scalar_one()

    route = Route(
        dataset_id=dataset.id,
        route_id="R2",
        agency_pk=agency_pk,
        route_long_name="臨時線",
        route_type=3,
    )
    db_session.add(route)
    db_session.flush()
    db_session.add(
        Trip(
            dataset_id=dataset.id,
            trip_id="T9",
            route_pk=route.pk,
            service_pk=service_pk,
            shape_pk=shape_pk,
        )
    )
    db_session.commit()

    row = client.get(url(dataset, "shapes")).json()["items"][0]

    # 代表は route_id 昇順の 1 件目（R1 = 短い名前 15）
    assert row["route_label"] == "15 ほか1路線"
    assert row["trip_count"] == 3


def test_shapes_list_marks_unused_shape(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**使われていない形状を空欄にしない。** Export には残るため。"""
    login_as(db_client, db_session, username="editor_shapes_list", role="editor")
    client = db_client
    created = client.post(url(dataset, "shapes"), json={"shape_id": "UNUSED"})
    assert created.status_code == 201, created.text

    rows = client.get(url(dataset, "shapes"), params={"shape_id": "eq:UNUSED"}).json()["items"]

    assert rows[0]["route_label"] == "（使用されていません）"
    assert rows[0]["trip_count"] == 0


def test_shape_usage_columns_are_not_filterable(client: TestClient) -> None:
    """絞り込みは提供しない（1 ページの集計を条件式にはできない）。
    `route_label` の並び替えは相関サブクエリで全件を対象にできるため許す。"""
    spec = client.get("/api/spec/tables/shapes").json()
    columns = {column["name"]: column for column in spec["columns"]}

    assert columns["route_label"]["sortable"] is True
    assert columns["route_label"]["filterable"] is False
    assert columns["route_label"]["editable"] is False
    assert columns["trip_count"]["sortable"] is False


def test_shapes_sortable_by_route_label(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """fixture の SHP1 は路線 15 が使う。使われていない形状(代表路線なし)を
    もう1つ足し、全件を対象に並び替えられることを確認する（1ページの
    集計ではない）。代表路線が無い形状は SQL 上 NULL なので、Postgres の
    既定どおり昇順では最後、降順では先頭に来る。"""
    login_as(db_client, db_session, username="editor_shapes_sort", role="editor")
    created = db_client.post(url(dataset, "shapes"), json={"shape_id": "UNUSED"})
    assert created.status_code == 201, created.text

    ascending = db_client.get(url(dataset, "shapes"), params={"sort": "route_label"}).json()[
        "items"
    ]
    assert ascending[0]["shape_id"] == "SHP1"
    assert ascending[-1]["shape_id"] == "UNUSED"

    descending = db_client.get(url(dataset, "shapes"), params={"sort": "-route_label"}).json()[
        "items"
    ]
    assert descending[0]["shape_id"] == "UNUSED"
    assert descending[-1]["shape_id"] == "SHP1"


def test_shape_usage_is_skipped_when_fields_exclude_it(
    client: TestClient, dataset: Dataset
) -> None:
    """`fields` で要求されていなければ集計しない（無駄なクエリを打たない）。"""
    row = client.get(url(dataset, "shapes"), params={"fields": "shape_id"}).json()["items"][0]

    assert "route_label" not in row
    assert "trip_count" not in row


# =============================================================================
# 停留所の一覧に「使用便数」を出す（UI 設計 6-1）
#
# `stop_id` だけでは使われているかどうか分からない。stop_times からの集計を
# 添えて、使われていない停留所を一覧で見分けられるようにする。
# =============================================================================
def test_stops_list_shows_trip_count(client: TestClient, dataset: Dataset) -> None:
    """fixture の S1 は T1・T2 の 2 便が通る。"""
    rows = client.get(url(dataset, "stops"), params={"stop_id": "eq:S1"}).json()["items"]

    assert rows[0]["trip_count"] == 2


def test_stops_list_marks_unused_stop(client: TestClient, dataset: Dataset) -> None:
    """**使われていない停留所を空欄にしない。** fixture の ST（親駅）は
    どの便からも直接参照されない（子の乗り場 S1 が参照される側）。"""
    rows = client.get(url(dataset, "stops"), params={"stop_id": "eq:ST"}).json()["items"]

    assert rows[0]["trip_count"] == 0


def test_stop_usage_column_is_not_filterable(client: TestClient) -> None:
    """絞り込みは提供しない（集計値を条件式にすると別の複雑さが要る）。
    並び替えは相関サブクエリで全件を対象にできるため許す。"""
    spec = client.get("/api/spec/tables/stops").json()
    columns = {column["name"]: column for column in spec["columns"]}

    assert columns["trip_count"]["sortable"] is True
    assert columns["trip_count"]["filterable"] is False
    assert columns["trip_count"]["editable"] is False


def test_stops_sortable_by_trip_count(client: TestClient, dataset: Dataset) -> None:
    """fixture は ST(親駅) だけ 0 件、S1/S2/S3 は 2 件。全件を対象に並び替える
    （1 ページぶんの集計ではなく、SQL 側で並び替えることの確認）。"""
    ascending = client.get(url(dataset, "stops"), params={"sort": "trip_count"}).json()["items"]
    assert ascending[0]["stop_id"] == "ST"
    assert ascending[0]["trip_count"] == 0
    assert all(row["trip_count"] == 2 for row in ascending[1:])

    descending = client.get(url(dataset, "stops"), params={"sort": "-trip_count"}).json()["items"]
    assert descending[-1]["stop_id"] == "ST"
    assert descending[-1]["trip_count"] == 0


def test_stop_usage_is_skipped_when_fields_exclude_it(client: TestClient, dataset: Dataset) -> None:
    """`fields` で要求されていなければ集計しない（無駄なクエリを打たない）。"""
    row = client.get(url(dataset, "stops"), params={"fields": "stop_id"}).json()["items"][0]

    assert "trip_count" not in row


# =============================================================================
# 便の一覧に「始発時刻」を出す
#
# trips.txt 自体には時刻が無い（stop_times にある）。一覧だけで発車の早い
# 便を見分けられるよう、最初の停留所の出発時刻を集計して添える。
# =============================================================================
def test_trips_list_shows_first_departure_time(client: TestClient, dataset: Dataset) -> None:
    items = {item["trip_id"]: item for item in client.get(url(dataset, "trips")).json()["items"]}

    # fixture（mini_feed_jp4）: T1 は stop_sequence=1 の出発が 07:00:00
    assert items["T1"]["first_departure_time"] == "07:00:00"
    # T2 は 24 時間超（25:30:00 系統）。始発は 24:50:00
    assert items["T2"]["first_departure_time"] == "24:50:00"


def test_first_departure_time_column_is_placed_right_after_trip_id(client: TestClient) -> None:
    """**便 ID の次に置く。** 一覧の列順は spec の列順そのままである。"""
    spec = client.get("/api/spec/tables/trips").json()

    assert [column["name"] for column in spec["columns"][:2]] == [
        "trip_id",
        "first_departure_time",
    ]


def test_first_departure_time_column_is_not_editable_or_sortable(client: TestClient) -> None:
    """集計値なので編集・並び替え・絞り込みは提供しない（`shapes` と同じ判断）。"""
    spec = client.get("/api/spec/tables/trips").json()
    columns = {column["name"]: column for column in spec["columns"]}

    assert columns["first_departure_time"]["editable"] is False
    assert columns["first_departure_time"]["sortable"] is False
    assert columns["first_departure_time"]["filterable"] is False


def test_first_departure_time_is_skipped_when_fields_exclude_it(
    client: TestClient, dataset: Dataset
) -> None:
    """`fields` で要求されていなければ集計しない（無駄なクエリを打たない）。"""
    row = client.get(url(dataset, "trips"), params={"fields": "trip_id"}).json()["items"][0]

    assert "first_departure_time" not in row


def test_filter_by_internal_pk(client: TestClient, dataset: Dataset) -> None:
    """**内部 pk で 1 行に絞れる**（要件42 の「指摘から直す画面へ」を支える）。

    品質チェックの指摘は `entity_pk` を持つ。画面はそれで一覧を 1 行に絞って
    開くため、`pk` での絞り込みが効くことは導線の前提である。

    GTFS ID ではなく pk で絞るのは、**ID が重複した壊れたフィード**（まさに
    指摘が出る状況）でも行が定まるからである。
    """
    rows = client.get(url(dataset, "stops"), params={"page_size": 5}).json()["items"]
    target = rows[1]

    body = client.get(url(dataset, "stops"), params={"pk": f"eq:{target['pk']}"}).json()

    assert [item["pk"] for item in body["items"]] == [target["pk"]]


def test_filter_by_unknown_column_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**綴り違いを黙って無視しない。** 絞り込めない列は 422 で理由を返す。

    無視すると「絞り込んだのに全件出ている」ことに気付けない。
    """
    response = client.get(url(dataset, "stops"), params={"created_by": "eq:1"})

    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "created_by"
