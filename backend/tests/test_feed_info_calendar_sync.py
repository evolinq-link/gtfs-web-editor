"""feed_info.txt の有効期間を calendar.txt へ揃える機能のテスト。

feed_info の有効期間だけ延ばしても calendar.txt の運行期間が古いままだと、
GTFS の解釈上その範囲外の日は運行しない扱いになる。利用者が feed_info の
期間を変えたときに、calendar.txt の全行を一括で揃えられることを確かめる。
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
    project = make_project(db_session, name="feed_info 同期")
    db_session.add(project)
    db_session.flush()
    item = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=item.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, item, result)
    db_session.commit()
    return item


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_feedinfo", role="editor")
    return db_client


def _feed_info_row(client: TestClient, dataset: Dataset) -> dict[str, object]:
    body = client.get(f"/api/datasets/{dataset.id}/feed-info", params={"page_size": 1}).json()
    return body["items"][0]


def _service_pk(client: TestClient, dataset: Dataset) -> int:
    body = client.get(f"/api/datasets/{dataset.id}/services").json()
    return int(body["items"][0]["pk"])


def _set_feed_info_dates(client: TestClient, dataset: Dataset, *, start: str, end: str) -> None:
    row = _feed_info_row(client, dataset)
    response = client.patch(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}",
        json={
            "feed_start_date": start,
            "feed_end_date": end,
            "version": row["version"],
        },
    )
    assert response.status_code == 200, response.text


def test_sync_updates_calendar_to_match_feed_info(client: TestClient, dataset: Dataset) -> None:
    """fixture では feed_info と calendar が同じ期間(20260401〜20260930)。
    feed_info だけ延ばしてから同期すると、calendar 側もそこへ揃う。"""
    _set_feed_info_dates(client, dataset, start="20260501", end="20261031")

    response = client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 1}

    pk = _service_pk(client, dataset)
    detail = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail").json()
    assert detail["calendar"]["start_date"] == "20260501"
    assert detail["calendar"]["end_date"] == "20261031"


def test_sync_is_a_noop_when_already_aligned(client: TestClient, dataset: Dataset) -> None:
    """fixture の calendar は既に feed_info と同じ期間なので、何もせず 0 件。"""
    response = client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 0}


def test_sync_bumps_service_version(client: TestClient, dataset: Dataset) -> None:
    """calendar / calendar_dates は services の version で守られている
    （設計書 D-7）。同期後は古い version での楽観ロックが効くこと。"""
    pk = _service_pk(client, dataset)
    before = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail").json()
    old_version = before["version"]

    _set_feed_info_dates(client, dataset, start="20260501", end="20261031")
    client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    conflict = client.put(
        f"/api/datasets/{dataset.id}/services/{pk}/calendar",
        json={
            "version": old_version,
            "monday": 1,
            "tuesday": 1,
            "wednesday": 1,
            "thursday": 1,
            "friday": 1,
            "saturday": 0,
            "sunday": 0,
            "start_date": "20260401",
            "end_date": "20260930",
        },
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "VERSION_CONFLICT"


def test_sync_requires_feed_info_dates(client: TestClient, dataset: Dataset) -> None:
    row = _feed_info_row(client, dataset)
    response = client.patch(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}",
        json={"feed_start_date": None, "feed_end_date": None, "version": row["version"]},
    )
    assert response.status_code == 200, response.text

    response = client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_viewer_cannot_sync(db_client: TestClient, db_session: Session, dataset: Dataset) -> None:
    login_as(db_client, db_session, username="viewer_feedinfo", role="viewer")

    response = db_client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    assert response.status_code == 403


def test_readonly_dataset_rejects_sync(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """読み取り専用の Dataset には入れない（要件16 の系）。"""
    _set_feed_info_dates(client, dataset, start="20260501", end="20261031")

    dataset.is_readonly = True
    db_session.commit()

    response = client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_READONLY"


def test_sync_is_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    from app.models.operations import AuditLog

    _set_feed_info_dates(client, dataset, start="20260501", end="20261031")
    client.post(f"/api/datasets/{dataset.id}/calendar/sync-to-feed-info")

    logs = (
        db_session.query(AuditLog)
        .filter(AuditLog.dataset_id == dataset.id, AuditLog.entity_type == "calendar")
        .all()
    )
    assert any("feed_info" in (log.summary or "") for log in logs)
