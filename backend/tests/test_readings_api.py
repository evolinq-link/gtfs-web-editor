"""読み仮名 API のテスト（API 設計 6-7 / 設計書 A-5-4）。

**M6 の受入条件を直接検証する。**
  「停留所名の読み仮名を一覧から編集でき、`ja-Hrkt` の ERROR が解消する」

GTFS-JP 移行で最も作業量が多い部分なので、`record_id` 方式と `field_value`
方式の優先順（前者が勝つ）まで固定する。ここを間違えると
「入力したのに反映されない」という説明不能な状態が起きる。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.validation.codes import Code
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="読み仮名")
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
    login_as(db_client, db_session, username="editor_read", role="editor")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def stop_pk(client: TestClient, dataset: Dataset, stop_id: str) -> int:
    body = client.get(url(dataset, "stops"), params={"stop_id": stop_id}).json()
    return int(body["items"][0]["pk"])


# =============================================================================
# 対象の一覧
# =============================================================================
def test_targets_come_from_spec(client: TestClient, dataset: Dataset) -> None:
    """**対象列は spec が持つ**（プロファイル依存 / 設計書 A-5-5）。"""
    response = client.get(url(dataset, "readings/targets"))

    assert response.status_code == 200
    targets = {(item["table"], item["field"]): item for item in response.json()["targets"]}

    # 停留所名の読み仮名は GTFS-JP で必須（50 音検索に使われる）
    assert targets[("stops", "stop_name")]["requirement"] == "必須"
    assert targets[("stops", "stop_name")]["severity_if_missing"] == "ERROR"
    # ルート名などは推奨
    assert targets[("routes", "route_long_name")]["severity_if_missing"] == "WARNING"


def test_targets_omit_missing_count_without_language(client: TestClient, dataset: Dataset) -> None:
    """`language` を指定しなければ集計しない（件数目的でない呼び出しを軽くする）。"""
    response = client.get(url(dataset, "readings/targets"))

    assert response.status_code == 200
    assert all(item["missing_count"] is None for item in response.json()["targets"])


def test_targets_report_missing_count_per_target(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**「⚪️の翻訳をつくる」入口の材料。** 対象ごとの欠落件数を返す。"""
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND language = 'ja-Hrkt' "
            "AND table_name = 'stops' AND record_id = 'S2'"
        ),
        {"ds": dataset.id},
    )
    db_session.commit()

    before = {
        (item["table"], item["field"]): item["missing_count"]
        for item in client.get(
            url(dataset, "readings/targets"), params={"language": "ja-Hrkt"}
        ).json()["targets"]
    }
    assert before[("stops", "stop_name")] >= 1

    pk = stop_pk(client, dataset, "S2")
    client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "うめた"},
    )

    after = {
        (item["table"], item["field"]): item["missing_count"]
        for item in client.get(
            url(dataset, "readings/targets"), params={"language": "ja-Hrkt"}
        ).json()["targets"]
    }
    assert after[("stops", "stop_name")] == before[("stops", "stop_name")] - 1


# =============================================================================
# 取得
# =============================================================================
def test_list_readings_returns_existing_translations(client: TestClient, dataset: Dataset) -> None:
    response = client.get(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "languages": "ja-Hrkt,en"},
    )

    assert response.status_code == 200
    items = {item["record_id"]: item for item in response.json()["items"]}
    assert items["S1"]["value"]
    assert items["S1"]["translations"]["ja-Hrkt"]["text"]
    assert items["S1"]["translations"]["ja-Hrkt"]["via"] in ("record_id", "field_value")


def test_record_id_method_wins_over_field_value(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**両方式が併存したら `record_id` が勝つ**（設計書 A-5-4）。

    どちらで解決されたかを `via` で見せないと、field_value 方式で入力した人が
    「反映されない」と感じる。
    """
    pk = stop_pk(client, dataset, "S1")
    value = client.get(url(dataset, f"stops/{pk}")).json()["stop_name"]

    # field_value 方式の行を直接入れる（別の読み）
    db_session.execute(
        text(
            "INSERT INTO translations "
            "(dataset_id, table_name, field_name, language, translation, field_value, "
            " extra_fields, version) "
            "VALUES (:ds, 'stops', 'stop_name', 'ja-Hrkt', 'べつのよみ', :value, '{}', 1)"
        ),
        {"ds": dataset.id, "value": value},
    )
    db_session.commit()

    # record_id 方式で設定する
    put = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": pk,
            "text": "ゆうせんされるよみ",
        },
    )
    assert put.status_code == 200, put.text

    body = client.get(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "record_pks": pk},
    ).json()
    reading = body["items"][0]["translations"]["ja-Hrkt"]

    assert reading["text"] == "ゆうせんされるよみ"
    assert reading["via"] == "record_id"


def test_field_value_method_is_reported_as_via(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`record_id` 方式が無ければ `field_value` 方式が使われ、そう表示される。"""
    pk = stop_pk(client, dataset, "S2")
    value = client.get(url(dataset, f"stops/{pk}")).json()["stop_name"]

    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND table_name = 'stops' "
            "AND field_name = 'stop_name' AND record_id = 'S2'"
        ),
        {"ds": dataset.id},
    )
    db_session.execute(
        text(
            "INSERT INTO translations "
            "(dataset_id, table_name, field_name, language, translation, field_value, "
            " extra_fields, version) "
            "VALUES (:ds, 'stops', 'stop_name', 'ja-Hrkt', 'ちめいべつのよみ', :value, '{}', 1)"
        ),
        {"ds": dataset.id, "value": value},
    )
    db_session.commit()

    body = client.get(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "record_pks": pk},
    ).json()

    assert body["items"][0]["translations"]["ja-Hrkt"]["via"] == "field_value"


# =============================================================================
# 欠落一覧（作業画面の中心）
# =============================================================================
def test_missing_lists_records_without_reading(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND language = 'ja-Hrkt' "
            "AND table_name = 'stops' AND record_id = 'S2'"
        ),
        {"ds": dataset.id},
    )
    db_session.commit()

    response = client.get(url(dataset, "readings/missing"))

    assert response.status_code == 200
    body = response.json()
    stops = [item for item in body["items"] if item["table"] == "stops"]
    assert any(item["record_id"] == "S2" for item in stops)
    # ERROR を先に返す（作業の優先順がそのまま並び順になる）
    assert body["items"][0]["severity"] == "ERROR"
    assert body["by_severity"]["ERROR"] >= 1


def test_missing_skips_records_without_value(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """元の値が空なら読みも要らない。空欄に読みを付ける作業は存在しない。"""
    db_session.execute(
        text("UPDATE stops SET stop_name = NULL WHERE dataset_id = :ds AND stop_id = 'S3'"),
        {"ds": dataset.id},
    )
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND table_name = 'stops' "
            "AND record_id = 'S3'"
        ),
        {"ds": dataset.id},
    )
    db_session.commit()

    body = client.get(url(dataset, "readings/missing")).json()

    assert all(item["record_id"] != "S3" for item in body["items"] if item["table"] == "stops")


def test_missing_can_filter_by_table(client: TestClient, dataset: Dataset) -> None:
    body = client.get(url(dataset, "readings/missing"), params={"tables": "routes"}).json()

    assert all(item["table"] == "routes" for item in body["items"])


def test_missing_can_filter_by_field(client: TestClient, dataset: Dataset) -> None:
    """テーブルに複数の対象列があっても、列まで絞れば混ざらない。"""
    body = client.get(
        url(dataset, "readings/missing"),
        params={"tables": "stops", "field": "stop_name"},
    ).json()

    assert all(item["table"] == "stops" and item["field"] == "stop_name" for item in body["items"])


def test_missing_reports_truncation(client: TestClient, dataset: Dataset) -> None:
    """打ち切りを隠さない。残件数が分からないと作業計画が立たない。"""
    body = client.get(url(dataset, "readings/missing"), params={"limit": 1}).json()

    assert body["returned"] <= 1
    if body["total"] > 1:
        assert body["truncated"] is True


# =============================================================================
# 受入条件: ERROR が解消する
# =============================================================================
def test_setting_reading_clears_the_validation_error(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**読み仮名を入れると `ja-Hrkt` の ERROR が消える**（M6 の受入条件）。

    これが GTFS-JP 移行作業の目的そのものである。
    """
    from app.services import validation_service

    # 1 件の読み仮名を消して ERROR を作る
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND table_name = 'stops' "
            "AND field_name = 'stop_name' AND language = 'ja-Hrkt' AND record_id = 'S2'"
        ),
        {"ds": dataset.id},
    )
    db_session.commit()

    before = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    db_session.commit()
    error_codes = db_session.execute(
        text("SELECT count(*) FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": before.id, "code": Code.JP_MISSING_STOP_NAME_READING.value},
    ).scalar_one()
    assert error_codes == 1, "前提となる ERROR が作れていない"

    # 画面と同じ経路で読み仮名を入れる
    pk = stop_pk(client, dataset, "S2")
    response = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": pk,
            "text": "ちゅうおうびょういん",
        },
    )
    assert response.status_code == 200, response.text

    # 再検証で ERROR が消える
    after = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    db_session.commit()
    remaining = db_session.execute(
        text("SELECT count(*) FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": after.id, "code": Code.JP_MISSING_STOP_NAME_READING.value},
    ).scalar_one()

    assert remaining == 0
    # 欠落一覧からも消える
    missing = client.get(url(dataset, "readings/missing")).json()
    assert all(
        not (item["table"] == "stops" and item["record_id"] == "S2") for item in missing["items"]
    )


# =============================================================================
# 登録・更新・削除
# =============================================================================
def test_upsert_updates_existing_row(client: TestClient, dataset: Dataset) -> None:
    pk = stop_pk(client, dataset, "S1")

    first = client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "よみ1"},
    ).json()
    second = client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "よみ2"},
    ).json()

    # 同じ行を更新する（重複行を作らない）
    assert first["translation_pk"] == second["translation_pk"]
    assert second["text"] == "よみ2"


def test_upsert_with_field_value_method(client: TestClient, dataset: Dataset) -> None:
    """`field_value` 方式は同じ表記すべてに効く。"""
    pk = stop_pk(client, dataset, "S1")

    response = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": pk,
            "text": "いっかつのよみ",
            "method": "field_value",
        },
    )

    assert response.status_code == 200
    assert response.json()["via"] == "field_value"


def test_upsert_english_translation(client: TestClient, dataset: Dataset) -> None:
    """読み仮名だけでなく英訳も同じ API で扱える（要件 GTFS-JP / A-5-4）。"""
    pk = stop_pk(client, dataset, "S1")

    response = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": pk,
            "language": "en",
            "text": "City Hall",
        },
    )

    assert response.status_code == 200
    assert response.json()["language"] == "en"


def test_upsert_rejects_non_reading_field(client: TestClient, dataset: Dataset) -> None:
    pk = stop_pk(client, dataset, "S1")

    response = client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_lat", "record_pk": pk, "text": "x"},
    )

    assert response.status_code == 422
    assert "available" in response.json()["error"]["details"]


def test_upsert_rejects_blank_text(client: TestClient, dataset: Dataset) -> None:
    pk = stop_pk(client, dataset, "S1")

    response = client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "   "},
    )

    assert response.status_code == 422


def test_delete_removes_both_methods(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**両方式の行を消す。** 片方が残ると「消したのに効いている」状態になる。"""
    pk = stop_pk(client, dataset, "S1")
    client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "よみA"},
    )
    client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": pk,
            "text": "よみB",
            "method": "field_value",
        },
    )

    response = client.delete(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "record_pk": pk},
    )

    assert response.status_code == 200
    assert response.json()["deleted"] == 2

    body = client.get(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "record_pks": pk},
    ).json()
    assert "ja-Hrkt" not in body["items"][0]["translations"]


def test_reading_writes_are_audited(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    pk = stop_pk(client, dataset, "S1")
    client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "かんさ"},
    )

    # `action` の語彙は設計書 E-7 が固定しているため、読み仮名の編集は
    # translations の UPDATE として記録する（entity_type で判別できる）。
    row = db_session.execute(
        text(
            "SELECT summary FROM audit_logs WHERE dataset_id = :ds "
            "AND action = 'UPDATE' AND entity_type = 'translations' "
            "ORDER BY id DESC LIMIT 1"
        ),
        {"ds": dataset.id},
    ).first()

    assert row is not None
    assert "ja-Hrkt" in row[0]


def test_viewer_cannot_edit_readings(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    login_as(db_client, db_session, username="viewer_read", role="viewer")
    pk = stop_pk(db_client, dataset, "S1")

    response = db_client.put(
        url(dataset, "readings"),
        json={"table": "stops", "field": "stop_name", "record_pk": pk, "text": "x"},
    )

    assert response.status_code == 403


# =============================================================================
# 同じ表記の一括設定（同じ文字を何度も打たせない）
# =============================================================================
def make_stop(client: TestClient, dataset: Dataset, stop_id: str, name: str) -> int:
    """同名の停留所を足す（同一停留所の別標柱・別ルートの同名に相当）。"""
    created = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": stop_id,
            "stop_name": name,
            "stop_lat": 35.7,
            "stop_lon": 139.8,
            "location_type": 0,
        },
    )
    assert created.status_code == 201, created.text
    return int(created.json()["pk"])


def test_same_value_counts_duplicates(client: TestClient, dataset: Dataset) -> None:
    """**同じ名前の停留所は実データに普通にある。** その件数を返す。

    画面は確定時に「まとめて設定しますか」と尋ねるので、その材料になる。
    """
    first = make_stop(client, dataset, "DUP1A", "北町（西口）")
    make_stop(client, dataset, "DUP1B", "北町（西口）")

    body = client.get(
        url(dataset, "readings/same-value"),
        params={"table": "stops", "field": "stop_name", "record_pk": first},
    ).json()

    assert body["value"] == "北町（西口）"
    assert body["count"] == 2
    assert {item["record_id"] for item in body["records"]} == {"DUP1A", "DUP1B"}
    # どちらにも個別の読みは入っていない
    assert body["record_reading_count"] == 0


def test_same_value_reports_existing_record_readings(client: TestClient, dataset: Dataset) -> None:
    """**個別に設定済みの数を伝える。**

    `record_id` 方式は `field_value` 方式より優先されるので、まとめても
    そこは変わらない。黙って「全部置き換えた」と言わせないために返す。
    """
    first = make_stop(client, dataset, "DUP2A", "東町")
    make_stop(client, dataset, "DUP2B", "東町")

    saved = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": first,
            "language": "ja-Hrkt",
            "text": "ひがしまち",
        },
    )
    assert saved.status_code == 200, saved.text

    body = client.get(
        url(dataset, "readings/same-value"),
        params={"table": "stops", "field": "stop_name", "record_pk": first},
    ).json()

    assert body["count"] == 2
    assert body["record_reading_count"] == 1


def test_field_value_method_covers_every_duplicate(client: TestClient, dataset: Dataset) -> None:
    """**まとめて設定すると同名の行すべてに効く**（`field_value` 方式 1 行）。

    「まとめて」を選んだときの結果がこれである。行を増やさずに全部を埋める。
    """
    first = make_stop(client, dataset, "DUP3A", "南町")
    other = make_stop(client, dataset, "DUP3B", "南町")

    saved = client.put(
        url(dataset, "readings"),
        json={
            "table": "stops",
            "field": "stop_name",
            "record_pk": first,
            "language": "ja-Hrkt",
            "text": "みなみまち",
            "method": "field_value",
        },
    )
    assert saved.status_code == 200, saved.text

    listed = client.get(
        url(dataset, "readings"),
        params={"table": "stops", "field": "stop_name", "languages": "ja-Hrkt"},
    ).json()["items"]
    by_pk = {item["record_pk"]: item for item in listed}

    # **どちらの行も埋まる**（1 行しか書いていない）
    assert by_pk[first]["translations"]["ja-Hrkt"]["text"] == "みなみまち"
    assert by_pk[other]["translations"]["ja-Hrkt"]["text"] == "みなみまち"


def test_same_value_with_empty_original_is_not_grouped(
    client: TestClient, dataset: Dataset
) -> None:
    """元の値が空の行は**まとめる対象にしない**（空文字が同じ、は同名ではない）。"""
    created = client.post(
        url(dataset, "stops"),
        json={
            "stop_id": "NONAME",
            "stop_name": "",
            "stop_lat": 35.7,
            "stop_lon": 139.8,
            "location_type": 0,
        },
    )
    if created.status_code != 201:
        pytest.skip("stop_name は必須のため空では作れない（この確認は不要）")

    body = client.get(
        url(dataset, "readings/same-value"),
        params={"table": "stops", "field": "stop_name", "record_pk": created.json()["pk"]},
    ).json()

    assert body["value"] is None
    assert body["count"] == 0
