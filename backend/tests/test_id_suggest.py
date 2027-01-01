"""次の GTFS ID の提案（API 設計 6-11）。

手でフィードを作るときの入力欄の初期値である。ここで固定したいのは
**「提案しない」判断のほう**で、実データで見つけた 2 つの失敗が根拠になる。

    agency_id = 7230001002032   … 法人番号。+1 すると別法人の番号になる
    trip_id   = 1平日・土日祝_10時00分_系統101002
                                … 系統と時刻を埋め込んだ ID。末尾を進めても無意味

どちらも「末尾が数字」なので形だけでは連番と区別できない。桁数と接頭辞の
長さで線を引き、越えたら空で返す（画面は欄を空のままにする）。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Dataset
from app.models.gtfs import Agency, Route, Stop
from tests.conftest import requires_db
from tests.factories import login_as, make_project

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    """空の Dataset。取り込まずに手で作る場面を再現する。"""
    project = make_project(db_session, name="採番")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="from-scratch", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_ids", role="editor")
    return db_client


def suggest(
    client: TestClient, dataset: Dataset, table: str, parent_pk: int | None = None
) -> dict[str, str]:
    params: dict[str, object] = {"table": table}
    if parent_pk is not None:
        params["parent_pk"] = parent_pk
    response = client.get(f"/api/datasets/{dataset.id}/new-row-defaults", params=params)
    assert response.status_code == 200, response.text
    return dict(response.json()["values"])


def add_stops(db_session: Session, dataset: Dataset, *stop_ids: str) -> dict[str, Stop]:
    created: dict[str, Stop] = {}
    for index, stop_id in enumerate(stop_ids):
        stop = Stop(
            dataset_id=dataset.id,
            stop_id=stop_id,
            stop_name=f"停留所{index}",
            stop_lat=36.7,
            stop_lon=137.2,
            # 子停留所（location_type=0）の親として参照するテストがあるため、
            # 親停留所の種別（駅）にしておく
            location_type=1,
        )
        db_session.add(stop)
        created[stop_id] = stop
    db_session.flush()
    db_session.commit()
    return created


# =============================================================================
# 空の Dataset
# =============================================================================
def test_first_row_starts_at_one(client: TestClient, dataset: Dataset) -> None:
    """1 行も無ければ `1`。区切りを含む形を勝手に押し付けない。"""
    assert suggest(client, dataset, "stops") == {"stop_id": "1"}
    assert suggest(client, dataset, "routes") == {"route_id": "1"}


def test_tables_without_gtfs_id_return_nothing(client: TestClient, dataset: Dataset) -> None:
    """ID を持たない表（親の pk で識別する）は提案しない。"""
    assert suggest(client, dataset, "stop_times") == {}
    assert suggest(client, dataset, "calendar") == {}


# =============================================================================
# 連番の続き
# =============================================================================
def test_continues_a_plain_series(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    add_stops(db_session, dataset, "1", "2", "3")

    assert suggest(client, dataset, "stops") == {"stop_id": "4"}


def test_keeps_zero_padding(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """**`0007` の次は `0008`。** 桁が崩れると表計算を経由したときに別 ID になる。"""
    db_session.add_all(
        [Route(dataset_id=dataset.id, route_id=value, route_type=3) for value in ("R0001", "R0002")]
    )
    db_session.flush()
    db_session.commit()

    assert suggest(client, dataset, "routes") == {"route_id": "R0003"}


def test_skips_a_taken_value(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """候補が既に使われていたらずらす（虫食いの ID 体系）。"""
    add_stops(db_session, dataset, "1", "3", "4")

    # 系列の最大は 4 なので 5。重複を作らないことが要点
    assert suggest(client, dataset, "stops") == {"stop_id": "5"}


def test_picks_the_larger_series(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """体系が混在する場合は行数が多いほうを採る。"""
    add_stops(db_session, dataset, "1", "2", "3", "TEMP9")

    assert suggest(client, dataset, "stops") == {"stop_id": "4"}


# =============================================================================
# 提案しない判断（実データで見つけた失敗）
# =============================================================================
def test_does_not_extend_a_corporate_number(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**法人番号（13 桁）を +1 しない。** 別法人の番号を作ってしまう。"""
    db_session.add(
        Agency(
            dataset_id=dataset.id,
            agency_id="7230001002032",
            agency_name="富山市",
            agency_url="https://example.jp",
            agency_timezone="Asia/Tokyo",
        )
    )
    db_session.flush()
    db_session.commit()

    assert suggest(client, dataset, "agency") == {}


def test_does_not_extend_a_meaningful_id(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """系統や時刻を埋め込んだ ID は延長しない（接頭辞が長すぎる）。"""
    add_stops(db_session, dataset, "1平日・土日祝_10時00分_系統101002")

    assert suggest(client, dataset, "stops") == {}


def test_does_not_invent_a_word_id(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`WEEKDAY` のような ID から `WEEKDAY2` を作らない。"""
    client.post(f"/api/datasets/{dataset.id}/services", json={"service_id": "WEEKDAY"})

    assert suggest(client, dataset, "services") == {}


# =============================================================================
# 停留所（親子 2 階層 / 枝番フラット）
# =============================================================================
def test_pole_number_under_a_parent(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """親を選べば**その中の枝番**を返す。`stop_code` も併せて返す。"""
    stops = add_stops(db_session, dataset, "1")
    parent = stops["1"]

    assert suggest(client, dataset, "stops", parent.pk) == {"stop_id": "1_01", "stop_code": "01"}

    # 標柱を 1 本足すと次は 02
    pole = Stop(
        dataset_id=dataset.id,
        stop_id="1_01",
        stop_name="駅前",
        stop_lat=36.7,
        stop_lon=137.2,
        parent_station_pk=parent.pk,
    )
    db_session.add(pole)
    db_session.flush()
    db_session.commit()

    assert suggest(client, dataset, "stops", parent.pk) == {"stop_id": "1_02", "stop_code": "02"}
    # 親を選ばなければ「次の停留所」の番号
    assert suggest(client, dataset, "stops") == {"stop_id": "2"}


def test_flat_pole_scheme(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """**親の行を作らない体系にも合わせる。**

    実在の GTFS-JP データで多い形（`10_01` / `10_02` / `11_01`）。この場合の
    「次の停留所」は `12_01` である。既にあるデータの形に合わせるのが要点。
    """
    add_stops(db_session, dataset, "10_01", "10_02", "11_01")

    assert suggest(client, dataset, "stops") == {"stop_id": "12_01", "stop_code": "01"}


def test_pole_code_is_unique_within_the_stop(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**枝番は `stop_code` からも読む。**

    `stop_id` だけを見ていると、枝番が `stop_code` にしか入っていない行と
    重複する（`1_1` + `stop_code=05` の隣に `stop_code=02` を作ってしまう）。
    """
    stops = add_stops(db_session, dataset, "1")
    parent = stops["1"]
    pole = Stop(
        dataset_id=dataset.id,
        stop_id="1_1",
        stop_code="05",
        stop_name="駅前",
        stop_lat=36.7,
        stop_lon=137.2,
        parent_station_pk=parent.pk,
    )
    db_session.add(pole)
    db_session.flush()
    db_session.commit()

    assert suggest(client, dataset, "stops", parent.pk) == {"stop_id": "1_06", "stop_code": "06"}


def test_pole_code_stops_at_99(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """**99 を越えたら提案しない。** 黙って 3 桁にすると案内の桁が崩れる。"""
    stops = add_stops(db_session, dataset, "1")
    parent = stops["1"]
    pole = Stop(
        dataset_id=dataset.id,
        stop_id="1_99",
        stop_code="99",
        stop_name="駅前",
        stop_lat=36.7,
        stop_lon=137.2,
        parent_station_pk=parent.pk,
    )
    db_session.add(pole)
    db_session.flush()
    db_session.commit()

    assert suggest(client, dataset, "stops", parent.pk) == {}


def test_pole_of_a_flat_group_is_counted_by_id(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**親の行が無い体系でも重ねない。**

    枝番フラット（`10_01` / `10_02`）では `parent_station` で辿れないので、
    同じ停留所番号を持つ ID から数える。基準に標柱を選ばれた場合も、
    `10_01_01` のような 3 階層を作らず停留所番号まで戻す。
    """
    stops = add_stops(db_session, dataset, "10_01", "10_02")

    assert suggest(client, dataset, "stops", stops["10_01"].pk) == {
        "stop_id": "10_03",
        "stop_code": "03",
    }


# =============================================================================
# 作成時の自動採番（画面の初期値が届かない経路のため）
# =============================================================================
def test_stop_code_is_filled_from_the_stop_id(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**ID の枝番と食い違わせない。** `1_07` を作れば `stop_code` は `07`。

    「次の空き番」ではなく利用者が決めた ID に従う。案内される番号は ID に
    書いた番号である。
    """
    stops = add_stops(db_session, dataset, "1")

    created = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "1_07",
            "stop_name": "駅前",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 0,
            "parent_station_pk": stops["1"].pk,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["stop_code"] == "07"


def test_stop_code_is_filled_from_the_parent(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """ID に枝番が無くても、親が分かれば**その停留所の次の空き番**を入れる。"""
    stops = add_stops(db_session, dataset, "1")
    parent = stops["1"]
    client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "1_01",
            "stop_name": "駅前",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 0,
            "parent_station_pk": parent.pk,
        },
    )

    created = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "SAKAE-B",
            "stop_name": "駅前",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 0,
            "parent_station_pk": parent.pk,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["stop_code"] == "02"


def test_given_stop_code_is_kept(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """入力された値は書き換えない（自動採番は空欄のときだけ）。"""
    stops = add_stops(db_session, dataset, "1")

    created = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "1_01",
            "stop_code": "A",
            "stop_name": "駅前",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 0,
            "parent_station_pk": stops["1"].pk,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["stop_code"] == "A"


def test_stop_group_gets_no_code(client: TestClient, dataset: Dataset) -> None:
    """**停留所グループ（location_type=1）には入れない。** 標柱ではない。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "1",
            "stop_name": "駅前",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 1,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["stop_code"] is None


def test_lone_stop_gets_no_code(client: TestClient, dataset: Dataset) -> None:
    """親も枝番も無ければ入れない。

    停留所番号の分からない標柱に `01` を与えると、**存在しないグループの
    1 本目**を名乗らせることになる。
    """
    created = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "5",
            "stop_name": "単独",
            "stop_lat": 36.7,
            "stop_lon": 137.2,
            "location_type": 0,
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["stop_code"] is None


# =============================================================================
# 発着時刻（便の中の順序）
# =============================================================================
def _make_trip(client: TestClient, dataset: Dataset, *, trip_id: str = "T1") -> dict[str, Any]:
    agency = client.post(
        f"/api/datasets/{dataset.id}/agency",
        json={
            "agency_id": "A1",
            "agency_name": "テスト交通",
            "agency_url": "https://example.jp",
            "agency_timezone": "Asia/Tokyo",
            "agency_lang": "ja",
        },
    ).json()
    service = client.post(
        f"/api/datasets/{dataset.id}/services", json={"service_id": "WEEKDAY"}
    ).json()
    route = client.post(
        f"/api/datasets/{dataset.id}/routes",
        json={"route_id": "R1", "agency_id_pk": agency["pk"], "route_type": 3},
    ).json()
    return client.post(
        f"/api/datasets/{dataset.id}/trips",
        json={"trip_id": trip_id, "route_id_pk": route["pk"], "service_id_pk": service["pk"]},
    ).json()


def test_stop_sequence_continues_the_chosen_trip(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """便を選ぶと、その便の中で次の `stop_sequence` を返す。"""
    stops = add_stops(db_session, dataset, "S1", "S2")
    trip = _make_trip(client, dataset)

    # まだ 1 件も無い便では 1 から
    assert suggest(client, dataset, "stop_times", trip["pk"]) == {"stop_sequence": "1"}

    first = client.post(
        f"/api/datasets/{dataset.id}/stop-times",
        json={
            "version": trip["version"],
            "trip_id_pk": trip["pk"],
            "stop_id_pk": stops["S1"].pk,
            "stop_sequence": 1,
        },
    )
    second = client.post(
        f"/api/datasets/{dataset.id}/stop-times",
        json={
            "version": trip["version"] + 1,
            "trip_id_pk": trip["pk"],
            "stop_id_pk": stops["S2"].pk,
            "stop_sequence": 2,
        },
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    assert suggest(client, dataset, "stop_times", trip["pk"]) == {"stop_sequence": "3"}
    # 便を選んでいなければ、どの便の続きかが決まらないので提案しない
    assert suggest(client, dataset, "stop_times") == {}


def test_stop_time_parent_pk_must_be_a_trip_in_this_dataset(
    client: TestClient, dataset: Dataset
) -> None:
    """他 Dataset の便を親にできない（要件5）。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/new-row-defaults",
        params={"table": "stop_times", "parent_pk": 999_999},
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "parent_pk"


def test_parent_pk_must_be_in_this_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """他 Dataset の停留所を親にできない（要件5）。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/new-row-defaults",
        params={"table": "stops", "parent_pk": 999_999},
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "parent_pk"


def test_parent_pk_is_only_for_stops_and_stop_times(client: TestClient, dataset: Dataset) -> None:
    """`parent_pk` は stops（枝番）と stop_times（順序）専用。他の表では意味を持たない。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/new-row-defaults", params={"table": "routes", "parent_pk": 1}
    )

    assert response.status_code == 422, response.text


def add_agency(db_session: Session, dataset: Dataset, *, agency_id: str | None = None) -> Agency:
    agency = Agency(
        dataset_id=dataset.id,
        agency_id=agency_id,
        agency_name=f"事業者{agency_id or ''}",
        agency_url="https://example.com",
        agency_timezone="Asia/Tokyo",
    )
    db_session.add(agency)
    db_session.flush()
    db_session.commit()
    return agency


def test_agency_id_defaults_to_the_only_agency(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """事業者が1つしかなければ、参照先の `agency_id` を自動で埋める。

    `routes` / `fare_attributes` / `attributions` の `agency_id` は GTFS 上、
    複数事業者がいるときだけ必須の列だが、外部バリデータ（MobilityData 等）は
    「推奨列が無い」と指摘する。事業者が1つに決まっているなら選ぶ余地が無い
    ので、新規行の初期値として埋める（強制ではなく提案。上書き可能）。
    """
    agency = add_agency(db_session, dataset, agency_id="EVOLINQ")

    assert suggest(client, dataset, "fare_attributes")["agency_id"] == str(agency.pk)
    assert suggest(client, dataset, "routes")["agency_id"] == str(agency.pk)
    assert suggest(client, dataset, "attributions")["agency_id"] == str(agency.pk)


def test_agency_id_not_suggested_without_agency(client: TestClient, dataset: Dataset) -> None:
    """事業者が1つも無ければ、選びようが無いので何も埋めない。"""
    assert "agency_id" not in suggest(client, dataset, "fare_attributes")


def test_agency_id_not_suggested_with_multiple_agencies(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """事業者が2つ以上あれば、どちらか決まらないので提案しない。"""
    add_agency(db_session, dataset, agency_id="A1")
    add_agency(db_session, dataset, agency_id="A2")

    assert "agency_id" not in suggest(client, dataset, "fare_attributes")


def test_unknown_table_is_404(client: TestClient, dataset: Dataset) -> None:
    """固定パスが汎用ルート（`/{resource}`）に食われていないことも兼ねる。"""
    response = client.get(f"/api/datasets/{dataset.id}/new-row-defaults", params={"table": "nope"})

    assert response.status_code == 404, response.text


def test_typed_id_yields_only_the_code(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**入力中の ID から枝番だけを返す。**

    画面が保存後に驚かないようにするため（作成時にサーバが埋める値を保存前に
    見せる）。ID は利用者が決めているので**上書きの提案はしない**。
    """
    add_stops(db_session, dataset, "1")

    response = client.get(
        f"/api/datasets/{dataset.id}/new-row-defaults", params={"table": "stops", "stop_id": "1_07"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["values"] == {"stop_code": "07"}


def test_half_typed_id_suggests_nothing(client: TestClient, dataset: Dataset) -> None:
    """打ちかけ（`1_`）では何も返さない。空欄を埋めに行かない。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/new-row-defaults", params={"table": "stops", "stop_id": "1_"}
    )

    assert response.json()["values"] == {}


def test_first_agency_id_is_not_invented(client: TestClient, dataset: Dataset) -> None:
    """**空の表でも `agency_id` は作らない。**

    日本では法人番号を使う慣行があり、`1` を置くと意味のない ID を勧めることに
    なる（既存の番号を +1 しないのと同じ理由）。法人番号は事業者情報
    （設計書 E-10）に入れておけばそちらが配られる。
    """
    assert suggest(client, dataset, "agency") == {}
    # 他の表は 1 から始める
    assert suggest(client, dataset, "routes") == {"route_id": "1"}


def test_first_service_id_is_not_invented(client: TestClient, dataset: Dataset) -> None:
    """**空の表でも `service_id` は作らない。**

    `service_id` は連番ではなく「平日」「土日祝」等の意味のある名前を付ける
    ID（`_SERVICES_SPEC` の `suggestions` 参照）。`1` を初期値に置くと、
    候補（`<datalist>`）を選ぶ前にまず数字を消す一手間が増えるだけで、
    `agency_id` と同じ失敗になる。
    """
    assert suggest(client, dataset, "services") == {}
    # 他の表は 1 から始める
    assert suggest(client, dataset, "routes") == {"route_id": "1"}
