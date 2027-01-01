"""Dataset の複製（設計書 E-11 / API 設計 5-6）。

**ここで固定したいのは「参照が新しい Dataset の中を向いていること」である。**
pk の張り替えを間違えると、複製した便が**元の Dataset の停留所**を指す。
DB の FK は Dataset をまたいだ参照を防げないので（FK は pk しか見ない）、
黙って壊れたデータができる。テストはそこを見る。
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.writer import export_to_zip
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import import_service, validation_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    """第3版のフィード（旧版 JP 拡張まで含む）を取り込んだ Dataset。"""
    project = make_project(db_session, name="複製")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="R7.10.1改正", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp3", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=ds.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_3",
        ).run()
    import_service.apply_import_result(db_session, ds, result)
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="admin_copy", role="admin")
    return db_client


def copy(client: TestClient, dataset: Dataset, name: str, depth: str) -> dict[str, Any]:
    response = client.post(f"/api/datasets/{dataset.id}/copy", json={"name": name, "depth": depth})
    assert response.status_code == 201, response.text
    return dict(response.json())


# `stop_times` と `shape_points` は `dataset_id` を持たない（設計書 D-10。
# 行数が桁違いなので共通列を置かない）。親を辿って数える。
VIA_PARENT = {
    "stop_times": ("trips", "trip_pk"),
    "shape_points": ("shapes", "shape_pk"),
}


def count(db_session: Session, table: str, dataset_id: int) -> int:
    parent = VIA_PARENT.get(table)
    if parent is None:
        sql = f"SELECT count(*) FROM {table} WHERE dataset_id = :ds"  # noqa: S608
    else:
        parent_table, column = parent
        sql = (
            f"SELECT count(*) FROM {table} c "  # noqa: S608
            f"JOIN {parent_table} p ON p.pk = c.{column} WHERE p.dataset_id = :ds"
        )
    return int(db_session.execute(text(sql), {"ds": dataset_id}).scalar_one())


# =============================================================================
# 段階（累積）
# =============================================================================
def test_agency_only(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """事業者情報だけ。停留所は来ない。"""
    body = copy(client, dataset, "事業者だけ", "agency")
    new_id = body["dataset"]["id"]

    assert body["copied_rows"].get("agency") == 1
    assert body["copied_rows"].get("feed_info") == 1
    assert "stops" not in body["copied_rows"]
    assert count(db_session, "stops", new_id) == 0
    # 旧版の事業者追加情報も事業者情報の一部として来る
    assert body["copied_rows"].get("jp_agency_info") == 1


def test_network_includes_stops_and_routes(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """+ 停留所・路線。便は来ない（改正で作り直す部分）。"""
    body = copy(client, dataset, "路線まで", "network")
    new_id = body["dataset"]["id"]

    assert body["copied_rows"]["stops"] == count(db_session, "stops", dataset.id)
    assert body["copied_rows"]["routes"] == count(db_session, "routes", dataset.id)
    assert "trips" not in body["copied_rows"]
    assert count(db_session, "stop_times", new_id) == 0


def test_all_copies_everything(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """+ 便・時刻。全テーブルの件数が一致する。"""
    body = copy(client, dataset, "全部", "all")
    new_id = body["dataset"]["id"]

    for table in ("agency", "stops", "routes", "trips", "stop_times", "calendar", "translations"):
        assert count(db_session, table, new_id) == count(db_session, table, dataset.id), table


# =============================================================================
# 参照の張り替え（**ここが本題**）
# =============================================================================
def test_references_point_inside_the_new_dataset(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**複製した行が元の Dataset を指していないこと。**

    FK は pk しか見ないため、張り替えを誤ると「別の事業者のデータを指す行」が
    黙って作られる（要件5）。全参照列を横断で確かめる。
    """
    new_id = copy(client, dataset, "参照の検証", "all")["dataset"]["id"]

    # (子テーブル, 参照列, 親テーブル)
    edges = (
        ("routes", "agency_pk", "agency"),
        ("trips", "route_pk", "routes"),
        ("trips", "service_pk", "services"),
        ("trips", "shape_pk", "shapes"),
        ("stop_times", "trip_pk", "trips"),
        ("stop_times", "stop_pk", "stops"),
        ("calendar", "service_pk", "services"),
        ("calendar_dates", "service_pk", "services"),
        ("shape_points", "shape_pk", "shapes"),
        ("stops", "parent_station_pk", "stops"),
        ("fare_rules", "fare_pk", "fare_attributes"),
        ("jp_agency_info", "agency_pk", "agency"),
    )
    for child, column, parent in edges:
        via = VIA_PARENT.get(child)
        # `dataset_id` を持たない子（stop_times / shape_points）は親で絞る
        if via is None:
            scope = "c.dataset_id = :new"
        else:
            # 表名はこのテストの定数（外部入力ではない）
            scope = (
                f"EXISTS (SELECT 1 FROM {via[0]} q "  # noqa: S608
                f"WHERE q.pk = c.{via[1]} AND q.dataset_id = :new)"
            )
        stray = db_session.execute(
            # 表名・列名はこのテストの定数（外部入力ではない）
            text(
                f"SELECT count(*) FROM {child} c "  # noqa: S608
                f"JOIN {parent} p ON p.pk = c.{column} "
                f"WHERE {scope} AND p.dataset_id <> :new"
            ),
            {"new": new_id},
        ).scalar_one()
        assert stray == 0, f"{child}.{column} が別 Dataset の {parent} を指している"


def test_copied_trip_keeps_its_stop_sequence(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """便の停車列が同じ停留所・同じ順序・同じ時刻で複製されること。"""
    new_id = copy(client, dataset, "停車列の検証", "all")["dataset"]["id"]

    def sequence(dataset_id: int) -> list[tuple[int, str, int]]:
        rows = db_session.execute(
            text(
                "SELECT st.stop_sequence, s.stop_id, st.departure_time "
                "FROM stop_times st "
                "JOIN stops s ON s.pk = st.stop_pk "
                "JOIN trips t ON t.pk = st.trip_pk "
                "WHERE t.dataset_id = :ds AND t.trip_id = :trip "
                "ORDER BY st.stop_sequence"
            ),
            {"ds": dataset_id, "trip": "T1"},
        ).all()
        return [(int(a), str(b), int(c)) for a, b, c in rows]

    assert sequence(new_id) == sequence(dataset.id)
    assert sequence(new_id), "停車列が空。複製できていない"


def test_generated_geometry_is_rebuilt(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`stops.geom` は生成列。複製した行でも座標から作られていること。"""
    new_id = copy(client, dataset, "幾何の検証", "network")["dataset"]["id"]

    missing = db_session.execute(
        text(
            "SELECT count(*) FROM stops "
            "WHERE dataset_id = :ds AND stop_lat IS NOT NULL AND geom IS NULL"
        ),
        {"ds": new_id},
    ).scalar_one()
    assert missing == 0


# =============================================================================
# 引き継がないもの
# =============================================================================
def test_original_zip_and_validation_are_not_inherited(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**取り込んだファイルと検査結果は持ち込まない。**

    複製の原本は「取り込んだファイル」ではないし、実行していない検査を
    「済み」に見せてはいけない。
    """
    body = copy(client, dataset, "引き継ぎの検証", "all")
    new = body["dataset"]

    assert new["original_filename"] is None
    # 検査は実行していない（概要の Validation が「未実行」であること）
    summary = client.get(f"/api/datasets/{new['id']}/summary").json()
    assert summary["validation"]["latest_run_id"] is None
    assert any("原本 ZIP" in note for note in body["notes"])
    assert any("Validation" in note for note in body["notes"])
    # 版とプロファイルは引き継ぐ（同じ事業者の次の改正だから）
    assert new["gtfs_jp_version"] == "jp_3"


def test_fare_attributes_exemption_is_inherited(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """複雑な運賃のみの申告も仕様設定として複製する。"""
    dataset.fare_attributes_exempt = True
    db_session.flush()

    body = copy(client, dataset, "複雑運賃の複製", "agency")

    assert body["dataset"]["fare_attributes_exempt"] is True


def test_duplicate_name_is_conflict(client: TestClient, dataset: Dataset) -> None:
    """同じ Project 内で名前は重複できない。"""
    copy(client, dataset, "同じ名前", "agency")

    response = client.post(
        f"/api/datasets/{dataset.id}/copy", json={"name": "同じ名前", "depth": "agency"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DUPLICATE_DATASET_NAME"


def test_editor_cannot_copy(db_client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """複製は Dataset の作成なので admin（editor では作れない）。"""
    login_as(db_client, db_session, username="editor_copy", role="editor")

    response = db_client.post(
        f"/api/datasets/{dataset.id}/copy", json={"name": "権限の検証", "depth": "agency"}
    )

    assert response.status_code == 403


def test_parent_station_is_relinked(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**親子 2 階層が新しい行どうしで繋がること。**

    `stops.parent_station` は自分自身への参照なので、INSERT ... SELECT の中では
    引けない（まだ入れていない行を指すことになる）。入れ終わってから繋ぎ直す
    実装が効いているかを見る。繋げないと標柱がどの停留所のものか分からなくなる。
    """
    parent = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "GRP1",
            "stop_name": "駅前",
            "stop_lat": 35.681,
            "stop_lon": 139.767,
            "location_type": 1,
        },
    )
    assert parent.status_code == 201, parent.text
    pole = client.post(
        f"/api/datasets/{dataset.id}/stops",
        json={
            "stop_id": "GRP1_01",
            "stop_name": "駅前",
            "stop_lat": 35.6811,
            "stop_lon": 139.7671,
            "location_type": 0,
            "parent_station_pk": parent.json()["pk"],
        },
    )
    assert pole.status_code == 201, pole.text

    new_id = copy(client, dataset, "親子の検証", "network")["dataset"]["id"]

    row = db_session.execute(
        text(
            "SELECT p.stop_id, p.dataset_id FROM stops c "
            "JOIN stops p ON p.pk = c.parent_station_pk "
            "WHERE c.dataset_id = :ds AND c.stop_id = 'GRP1_01'"
        ),
        {"ds": new_id},
    ).one()

    assert row.stop_id == "GRP1"
    # **元の Dataset の親を指していないこと**（ここを外すと壊れたまま気付けない）
    assert int(row.dataset_id) == new_id


def test_copy_does_not_report_missing_files(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**複製に「必須ファイルが無い」と言わせない。**

    ファイルの有無は取り込み台帳（`dataset_files`）から見ていたが、複製と
    手で作った Dataset には台帳の行が無い。台帳だけを見ると、データが揃って
    いるのに必須ファイルが全部欠けていることになる（実データで 8 件の ERROR）。
    **Export が書くもの**が「ある」ファイルなので、行があるテーブルを含める。
    """
    new_id = copy(client, dataset, "検査の検証", "all")["dataset"]["id"]

    # 画面からは Job で走るが、ここでは同期に呼ぶ（worker を待たない）
    target = db_session.get(Dataset, new_id)
    assert target is not None
    run = validation_service.validate_dataset(db_session, target, trigger="manual")

    codes = [
        row.code
        for row in db_session.execute(
            text("SELECT code FROM validation_issues WHERE run_id = :run"), {"run": run.id}
        ).all()
    ]
    assert "MISSING_REQUIRED_FILE" not in codes, sorted(set(codes))


# =============================================================================
# 複製後の独自列（要件6 / レビュー指摘）
# =============================================================================
def test_copy_then_export_keeps_unknown_columns_and_values(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**複製は dataset_files 台帳を引き継がないが、独自列を失わない。**

    エクスポーターが extra_fields のキーを見て列を戻すため、既存の複製済み
    Dataset も再出力で独自列の名前と値が保持される。
    """
    new_id = copy(client, dataset, "独自列の複製", "network")["dataset"]["id"]
    assert (
        db_session.execute(
            text("SELECT count(*) FROM dataset_files WHERE dataset_id = :ds"), {"ds": new_id}
        ).scalar_one()
        == 0
    )

    target = db_session.get(Dataset, new_id)
    assert target is not None
    exported = tmp_path / "copied.zip"
    export_to_zip(db_session, target, exported, target_spec="as_imported", profile="gtfs_jp_3")

    with zipfile.ZipFile(exported) as archive:
        lines = archive.read("stops.txt").decode("utf-8-sig").splitlines()
    header = lines[0].split(",")
    assert "memo" in header
    rows = [line.split(",") for line in lines[1:]]
    id_index = header.index("stop_id")
    memo_index = header.index("memo")
    memos = {row[id_index]: row[memo_index] for row in rows}
    assert memos["ST"] == "親駅"
    assert memos["S1"] == "のりば1"


def test_export_unknown_columns_without_ledger_handles_varied_keys(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """台帳が無い Dataset で、行ごとに異なる独自列・空値・既知列との衝突を扱う。"""
    new_id = copy(client, dataset, "独自列の行差異", "all")["dataset"]["id"]
    db_session.execute(
        text(
            "UPDATE stops SET extra_fields = CAST(:v AS jsonb) "
            "WHERE dataset_id = :ds AND stop_id = :sid"
        ),
        {
            "v": '{"memo": "値1", "only_row1": "x", "stop_name": "衝突しない"}',
            "ds": new_id,
            "sid": "S1",
        },
    )
    db_session.execute(
        text(
            "UPDATE stops SET extra_fields = CAST(:v AS jsonb) "
            "WHERE dataset_id = :ds AND stop_id = :sid"
        ),
        {"v": '{"memo": "", "only_row2": ""}', "ds": new_id, "sid": "S2"},
    )
    db_session.execute(
        text("UPDATE trips SET extra_fields = CAST(:v AS jsonb) WHERE dataset_id = :ds"),
        {
            "v": '{"jp_office_id": "OLD", "route_id": "BAD", "custom_z": "z", "custom_a": "a"}',
            "ds": new_id,
        },
    )
    db_session.commit()

    target = db_session.get(Dataset, new_id)
    assert target is not None
    jp4 = tmp_path / "varied_jp4.zip"
    export_to_zip(db_session, target, jp4, target_spec="gtfs_jp_4", profile="gtfs_jp_3")
    with zipfile.ZipFile(jp4) as archive:
        stops_header = archive.read("stops.txt").decode("utf-8-sig").splitlines()[0].split(",")
        trips_header = archive.read("trips.txt").decode("utf-8-sig").splitlines()[0].split(",")
        stops_rows = [
            dict(zip(stops_header, line.split(","), strict=False))
            for line in archive.read("stops.txt").decode("utf-8-sig").splitlines()[1:]
        ]
        trips_rows = [
            dict(zip(trips_header, line.split(","), strict=False))
            for line in archive.read("trips.txt").decode("utf-8-sig").splitlines()[1:]
        ]

    # 独自列は一定の順序（台帳の未知列 → その他は昇順）で追加され、重複しない
    for name in ("memo", "only_row1", "only_row2"):
        assert stops_header.count(name) == 1
    assert stops_header.index("only_row1") < stops_header.index("only_row2")
    assert stops_header.count("stop_name") == 1
    by_id = {row["stop_id"]: row for row in stops_rows}
    assert by_id["S1"]["memo"] == "値1"
    assert by_id["S1"]["only_row1"] == "x"
    assert by_id["S2"]["memo"] == ""
    assert by_id["S2"]["only_row2"] == ""
    assert by_id["S1"]["only_row2"] == ""

    # 旧版拡張（jp4 では出力しない）と既知列は独自列として再追加しない
    assert "jp_office_id" not in trips_header
    assert "route_id" in trips_header and trips_header.count("route_id") == 1
    assert "custom_a" in trips_header and "custom_z" in trips_header
    assert trips_header.index("custom_a") < trips_header.index("custom_z")
    assert all(row["route_id"] != "BAD" for row in trips_rows)
