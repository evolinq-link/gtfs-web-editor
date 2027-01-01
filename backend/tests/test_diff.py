"""差分（Diff）の作成・持ち運び・適用（要件25 / 設計書 E-8 / API 設計 9章）。

**この機能の値打ちは「同じ修正を 2 度入れなくて済む」ことにある。** テストも
その筋で書く: A で直す → 差分にする → JSON で持ち出す → 取り込む → B へ当てる。

`record_key` が GTFS の自然キーであること（内部 pk では別 Dataset で意味を
持たない）を、**別 Dataset へ当てられること**によって確かめる。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="差分")
    db_session.add(item)
    db_session.flush()
    return item


def make_dataset(db_session: Session, project: Project, name: str, tmp_path: Path) -> Dataset:
    """同じフィードを取り込んだ Dataset。改正前後を模す。"""
    dataset = Dataset(project_id=project.id, name=name, source_type="upload", status="ready")
    db_session.add(dataset)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / f"{name}.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)
    db_session.commit()
    return dataset


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_diff", role="editor")
    return db_client


def edit_stop_name(client: TestClient, dataset: Dataset, stop_id: str, name: str) -> None:
    """画面と同じ経路で 1 行直す（監査ログが残る）。"""
    row = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"stop_id": f"eq:{stop_id}"}
    ).json()
    item = row["items"][0]
    response = client.patch(
        f"/api/datasets/{dataset.id}/stops/{item['pk']}",
        json={"version": item["version"], "stop_name": name},
    )
    assert response.status_code == 200, response.text


def stop_name(client: TestClient, dataset: Dataset, stop_id: str) -> str:
    row = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"stop_id": f"eq:{stop_id}"}
    ).json()
    return str(row["items"][0]["stop_name"])


# =============================================================================
# 作成
# =============================================================================
def test_diff_is_built_from_the_audit_log(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**監査ログから組み立てる**（設計書 E-8）。差分の二重管理をしない。"""
    dataset = make_dataset(db_session, project, "改正前", tmp_path)
    edit_stop_name(client, dataset, "S1", "中央病院（西口）")

    created = client.post(
        "/api/diff-sets",
        json={"name": "停留所名の修正", "source_dataset_id": dataset.id},
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["entry_count"] == 1
    assert body["status"] == "open"

    entries = client.get(f"/api/diff-sets/{body['id']}/entries").json()
    assert entries[0]["operation"] == "UPDATE"
    assert entries[0]["table_name"] == "stops"
    # **内部 pk ではなく GTFS の自然キー**（別 Dataset へ当てるため）
    assert entries[0]["record_key"] == {"stop_id": "S1"}
    assert entries[0]["after_data"]["stop_name"] == "中央病院（西口）"


def test_repeated_edits_become_one_entry(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**同じ行を何度直しても 1 件。** 適用先で中間状態を経由させない。"""
    dataset = make_dataset(db_session, project, "何度も直す", tmp_path)
    edit_stop_name(client, dataset, "S1", "一度目")
    edit_stop_name(client, dataset, "S1", "二度目")
    edit_stop_name(client, dataset, "S1", "三度目")

    body = client.post(
        "/api/diff-sets", json={"name": "まとめ", "source_dataset_id": dataset.id}
    ).json()

    assert body["entry_count"] == 1
    entries = client.get(f"/api/diff-sets/{body['id']}/entries").json()
    assert entries[0]["after_data"]["stop_name"] == "三度目"


# =============================================================================
# 持ち運び（要件25）と適用
# =============================================================================
def test_diff_travels_as_json_and_applies_to_another_dataset(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**この機能の値打ちそのもの。**

    A で直した内容を JSON にして、別インスタンスから来たものとして取り込み、
    B へ当てる。`record_key` が自然キーでなければここが通らない。
    """
    source = make_dataset(db_session, project, "改正前", tmp_path)
    target = make_dataset(db_session, project, "改正後", tmp_path)

    edit_stop_name(client, source, "S1", "中央病院（西口）")
    diff_id = client.post(
        "/api/diff-sets", json={"name": "停留所名の修正", "source_dataset_id": source.id}
    ).json()["id"]

    # JSON として持ち出す（要件25 の形式）
    exported: dict[str, Any] = client.get(f"/api/diff-sets/{diff_id}/export").json()
    assert exported["format_version"] == "1.0"
    assert exported["entries"][0]["record_key"] == {"stop_id": "S1"}

    # 別インスタンスから来たものとして取り込む
    imported = client.post("/api/diff-sets/import", json=exported)
    assert imported.status_code == 201, imported.text
    imported_id = imported.json()["id"]

    # 当てる前に試す
    check = client.post(f"/api/datasets/{target.id}/diff-sets/{imported_id}/dry-run").json()
    assert check["applicable"] is True
    assert check["summary"] == {"total": 1, "resolvable": 1, "unresolvable": 0}

    assert stop_name(client, target, "S1") != "中央病院（西口）"

    applied = client.post(f"/api/datasets/{target.id}/diff-sets/{imported_id}/apply", json={})
    assert applied.status_code == 200, applied.text
    outcome = applied.json()
    assert outcome["applied"] == 1
    assert outcome["failed"] == []
    # **適用したら必ず検査する**（要件25）
    assert outcome["validation_run_id"] > 0

    assert stop_name(client, target, "S1") == "中央病院（西口）"


def test_delete_and_insert_apply_too(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """削除と追加も運べること（UPDATE だけでは実務に足りない）。"""
    source = make_dataset(db_session, project, "元", tmp_path)
    target = make_dataset(db_session, project, "先", tmp_path)

    created = client.post(
        f"/api/datasets/{source.id}/stops",
        json={
            "stop_id": "NEW1",
            "stop_name": "新しい停留所",
            "stop_lat": 35.7,
            "stop_lon": 139.8,
            "location_type": 0,
        },
    )
    assert created.status_code == 201, created.text

    diff_id = client.post(
        "/api/diff-sets", json={"name": "停留所の追加", "source_dataset_id": source.id}
    ).json()["id"]

    check = client.post(f"/api/datasets/{target.id}/diff-sets/{diff_id}/dry-run").json()
    assert check["applicable"] is True

    applied = client.post(f"/api/datasets/{target.id}/diff-sets/{diff_id}/apply", json={}).json()
    assert applied["applied"] == 1
    assert stop_name(client, target, "NEW1") == "新しい停留所"


def test_unresolvable_entries_are_reported_before_applying(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**当てられないものを先に示す**（API 設計 9章）。適用は 422 で止まる。"""
    source = make_dataset(db_session, project, "元データ", tmp_path)
    target = make_dataset(db_session, project, "先データ", tmp_path)

    edit_stop_name(client, source, "S1", "直した名前")
    diff_id = client.post(
        "/api/diff-sets", json={"name": "当てられない差分", "source_dataset_id": source.id}
    ).json()["id"]

    # 適用先から対象の行を消しておく
    db_session.execute(
        text(
            "DELETE FROM stop_times WHERE stop_pk IN "
            "(SELECT pk FROM stops WHERE dataset_id = :ds AND stop_id = 'S1')"
        ),
        {"ds": target.id},
    )
    db_session.execute(
        text("DELETE FROM stops WHERE dataset_id = :ds AND stop_id = 'S1'"), {"ds": target.id}
    )
    db_session.flush()

    check = client.post(f"/api/datasets/{target.id}/diff-sets/{diff_id}/dry-run").json()
    assert check["applicable"] is False
    assert check["unresolvable"][0]["reason"] == "RECORD_NOT_FOUND"
    assert "S1" in str(check["unresolvable"][0]["record_key"])

    failed = client.post(f"/api/datasets/{target.id}/diff-sets/{diff_id}/apply", json={})
    assert failed.status_code == 422
    assert failed.json()["error"]["code"] == "DIFF_APPLY_FAILED"


def test_unknown_format_is_rejected(client: TestClient) -> None:
    """**未知の形式は受け取らない。** 黙って壊れた差分を作らない。"""
    response = client.post("/api/diff-sets/import", json={"format_version": "9.9", "entries": [{}]})

    assert response.status_code == 422
    assert response.json()["error"]["details"]["supported"] == "1.0"


def test_diff_for_another_feed_warns(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**別の内容の Dataset へ当てようとしたら警告する**（API 設計 9章）。"""
    source = make_dataset(db_session, project, "こちら", tmp_path)
    other = Dataset(project_id=project.id, name="まったく別", source_type="upload", status="ready")
    db_session.add(other)
    db_session.flush()
    db_session.commit()

    edit_stop_name(client, source, "S1", "直した")
    diff_id = client.post(
        "/api/diff-sets", json={"name": "別物へ", "source_dataset_id": source.id}
    ).json()["id"]

    check = client.post(f"/api/datasets/{other.id}/diff-sets/{diff_id}/dry-run").json()

    assert check["base_matches"] is False
    assert check["base_warning"]


def test_viewer_cannot_apply(
    db_client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """適用は apply_diff（editor 以上）。閲覧者は一覧までしか触れない。"""
    dataset = make_dataset(db_session, project, "権限", tmp_path)
    login_as(db_client, db_session, username="viewer_diff", role="viewer")

    assert db_client.get("/api/diff-sets").status_code == 200
    assert (
        db_client.post(
            "/api/diff-sets", json={"name": "x", "source_dataset_id": dataset.id}
        ).status_code
        == 403
    )
    assert db_client.post(f"/api/datasets/{dataset.id}/diff-sets/1/dry-run").status_code == 403
