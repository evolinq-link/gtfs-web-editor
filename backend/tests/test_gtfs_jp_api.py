"""旧版 JP 拡張テーブルの編集 API（API 設計 6-9 / 設計書 D-14）。

**第4.0版では作成不要なファイルでも、作る手段は要る。** 旧版で出力する運用
（`export_target_spec`）では手で用意する必要があり、取り込んだ旧版の行を
直せないのも不便である。ここで検証するのは次の 3 点。

  1. `/api/datasets/{ds}/jp/{name}` が汎用ルートに食われていないこと
  2. 汎用の行編集と同じ規則（version 必須・Audit）で書けること
  3. 親 1 件につき 1 行のテーブルの二重作成が 409 ROW_EXISTS になること
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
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
    """第4.0版のフィード。旧版拡張の行は 1 件も無い状態から始める。"""
    project = make_project(db_session, name="旧版拡張の編集")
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
    login_as(db_client, db_session, username="editor_jp", role="editor")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def agency_pk(client: TestClient, dataset: Dataset) -> int:
    body = client.get(url(dataset, "agency")).json()
    return int(body["items"][0]["pk"])


# =============================================================================
# ルーティング
# =============================================================================
def test_jp_paths_are_not_swallowed_by_the_generic_route(
    client: TestClient, dataset: Dataset
) -> None:
    """**`jp/offices` が `{resource}/{pk}` と読まれていないこと。**

    汎用ルートを先に登録すると `pk="offices"` として 422 になる。
    登録順が崩れたらここで落ちる（app/main.py のコメント参照）。
    """
    response = client.get(url(dataset, "jp/offices"))

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_unknown_jp_resource_is_404(client: TestClient, dataset: Dataset) -> None:
    """未知の名前は 404（「型が違う」ではなく「無い」）。"""
    assert client.get(url(dataset, "jp/passwords")).status_code == 404


# =============================================================================
# agency_jp.txt（親 1 件につき 1 行）
# =============================================================================
def test_create_agency_info(client: TestClient, dataset: Dataset) -> None:
    """事業者追加情報を作れる。参照列は `<列名>_pk` で指定する。"""
    pk = agency_pk(client, dataset)

    response = client.post(
        url(dataset, "jp/agency-info"),
        json={
            "agency_id_pk": pk,
            "agency_official_name": "テスト自動車株式会社",
            "agency_zip_number": "1000001",
            "agency_address": "東京都千代田区千代田一丁目一番",
            "agency_president_pos": "代表取締役",
            "agency_president_name": "山田太郎",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    # 主キーは親の pk（1:0..1 を主キーで強制している / 設計書 D-14）
    assert body["pk"] == pk
    assert body["agency_official_name"] == "テスト自動車株式会社"
    # 参照は展開形で返る（ID だけでは誰の行か分からない）
    assert body["agency_id"]["agency_id"] == "A1"
    assert body["agency_id"]["agency_name"]

    listed = client.get(url(dataset, "jp/agency-info")).json()
    assert listed["total"] == 1


def test_create_agency_info_twice_is_conflict(client: TestClient, dataset: Dataset) -> None:
    """**2 度目は 409 ROW_EXISTS。** 主キー違反の生の文面は見せない。"""
    pk = agency_pk(client, dataset)
    payload = {"agency_id_pk": pk, "agency_official_name": "一度目"}
    assert client.post(url(dataset, "jp/agency-info"), json=payload).status_code == 201

    response = client.post(
        url(dataset, "jp/agency-info"), json={**payload, "agency_official_name": "二度目"}
    )

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["error"]["code"] == "ROW_EXISTS"
    assert "既にあります" in body["error"]["message"]


def test_create_agency_info_requires_the_parent(client: TestClient, dataset: Dataset) -> None:
    """親の指定が無ければ 422（必須列の欠落）。"""
    response = client.post(url(dataset, "jp/agency-info"), json={"agency_official_name": "親なし"})

    assert response.status_code == 422, response.text


def test_update_and_delete_agency_info(client: TestClient, dataset: Dataset) -> None:
    """更新・削除は汎用と同じ規則（`version` 必須）。"""
    pk = agency_pk(client, dataset)
    created = client.post(
        url(dataset, "jp/agency-info"),
        json={"agency_id_pk": pk, "agency_official_name": "旧名"},
    ).json()

    # version 無しの更新は 422
    assert (
        client.patch(
            url(dataset, f"jp/agency-info/{pk}"), json={"agency_official_name": "新名"}
        ).status_code
        == 422
    )

    updated = client.patch(
        url(dataset, f"jp/agency-info/{pk}"),
        json={"version": created["version"], "agency_official_name": "新名"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["agency_official_name"] == "新名"

    version = updated.json()["version"]
    deleted = client.delete(url(dataset, f"jp/agency-info/{pk}"), params={"version": version})
    assert deleted.status_code == 200, deleted.text

    # 親は残る（旧版の追加情報だけを消した）
    assert client.get(url(dataset, "jp/agency-info")).json()["total"] == 0
    assert client.get(url(dataset, f"agency/{pk}")).status_code == 200


def test_cannot_move_the_row_to_another_agency(client: TestClient, dataset: Dataset) -> None:
    """**対象の付け替えは拒否する。** 主キーが変わり、画面が持つ pk が別の行を指す。"""
    pk = agency_pk(client, dataset)
    created = client.post(
        url(dataset, "jp/agency-info"), json={"agency_id_pk": pk, "agency_official_name": "元"}
    ).json()
    other = client.post(
        url(dataset, "agency"),
        json={
            "agency_id": "A2",
            "agency_name": "第二交通",
            "agency_url": "https://example.jp",
            "agency_timezone": "Asia/Tokyo",
            "agency_lang": "ja",
        },
    ).json()

    response = client.patch(
        url(dataset, f"jp/agency-info/{pk}"),
        json={"version": created["version"], "agency_id_pk": other["pk"]},
    )

    assert response.status_code == 422, response.text
    # 入力欄に戻せる列名で返す（`agency_pk` ではなく `agency_id`）
    assert response.json()["error"]["details"]["field"] == "agency_id"


def test_cannot_point_at_another_datasets_agency(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**Dataset をまたいだ親の指定を弾く（要件5）。**

    DB の FK は pk しか見ないため、ここで見なければ他事業者のデータを指す
    行を作れてしまう。この表は `dataset_id` を持つが、確認は登録簿側で行う。
    """
    other = Dataset(
        project_id=dataset.project_id, name="別 feed", source_type="upload", status="ready"
    )
    db_session.add(other)
    db_session.flush()
    zip_path = build_zip("mini_feed_jp4", tmp_path / "other.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=other.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, other, result)
    db_session.commit()

    foreign_pk = int(client.get(f"/api/datasets/{other.id}/agency").json()["items"][0]["pk"])

    response = client.post(
        url(dataset, "jp/agency-info"),
        json={"agency_id_pk": foreign_pk, "agency_official_name": "他 Dataset の事業者"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["field"] == "agency_id_pk"


def test_viewer_cannot_create_agency_info(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """閲覧者は書けない（権限は汎用の編集と同じ）。"""
    login_as(db_client, db_session, username="viewer_jp", role="viewer")

    response = db_client.post(url(dataset, "jp/agency-info"), json={"agency_id_pk": 1})

    assert response.status_code == 403


# =============================================================================
# office_jp.txt（独立した ID を持つ）
# =============================================================================
def test_office_crud(client: TestClient, dataset: Dataset) -> None:
    """営業所は独立したテーブル。ID の重複は 409。"""
    created = client.post(
        url(dataset, "jp/offices"),
        json={"office_id": "O1", "office_name": "中央営業所", "office_phone": "03-0000-0000"},
    )
    assert created.status_code == 201, created.text
    pk = created.json()["pk"]

    duplicate = client.post(
        url(dataset, "jp/offices"), json={"office_id": "O1", "office_name": "重複"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "DUPLICATE_GTFS_ID"

    # キーワード検索も汎用のまま効く
    found = client.get(url(dataset, "jp/offices"), params={"q": "中央"}).json()
    assert [item["pk"] for item in found["items"]] == [pk]

    version = created.json()["version"]
    assert (
        client.delete(url(dataset, f"jp/offices/{pk}"), params={"version": version}).status_code
        == 200
    )


def test_pattern_can_be_created(client: TestClient, dataset: Dataset) -> None:
    """停車パターンのマスタも作れる（第3版で出力する場合に要る）。"""
    response = client.post(
        url(dataset, "jp/patterns"),
        json={
            "jp_pattern_id": "P1",
            "origin_stop": "駅前",
            "via_stop": "市役所前",
            "destination_stop": "車庫前",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["destination_stop"] == "車庫前"


# =============================================================================
# 画面が編集を出せること（spec）
# =============================================================================
def test_spec_marks_legacy_jp_tables_editable(client: TestClient) -> None:
    """**Tier C でも `editable=true`。** ただし旧版であることは伝える。"""
    spec = client.get("/api/spec/tables/jp_agency_info").json()

    assert spec["tier"] == "C"
    assert spec["editable"] is True
    assert spec["legacy_jp"] is True
    # 第4.0版のテーブルには旗を立てない
    assert client.get("/api/spec/tables/agency").json()["legacy_jp"] is False
