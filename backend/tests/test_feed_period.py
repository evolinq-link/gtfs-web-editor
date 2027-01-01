"""Dataset の有効期間が、取り込み後の編集に追従することのテスト。

以前は取り込み時にしか導出しておらず、feed_info / calendar を画面で直しても
Dataset.feed_end_date が古いままだった（概要画面の表示と、期限切れ警告メールの
基準日がずれる）。`app.models.feed_period` の flush フックで追従させている。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import feed_expiry_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="有効期間の追従")
    db_session.add(project)
    db_session.flush()
    item = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()

    # mini_feed_jp4: feed_info 20260401〜20260930、calendar も同じ期間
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
    login_as(db_client, db_session, username="editor_feed_period", role="editor")
    return db_client


def _feed_info_row(client: TestClient, dataset: Dataset) -> dict[str, object]:
    return client.get(f"/api/datasets/{dataset.id}/feed-info", params={"page_size": 1}).json()[
        "items"
    ][0]


def _reload(db_session: Session, dataset: Dataset) -> Dataset:
    db_session.expire_all()
    reloaded = db_session.get(Dataset, dataset.id)
    assert reloaded is not None
    return reloaded


def test_import_sets_period_from_feed_info(db_session: Session, dataset: Dataset) -> None:
    current = _reload(db_session, dataset)
    assert (current.feed_start_date, current.feed_end_date) == (date(2026, 4, 1), date(2026, 9, 30))


def test_editing_feed_info_updates_dataset_period(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    row = _feed_info_row(client, dataset)
    response = client.patch(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}",
        json={"feed_end_date": "20270331", "version": row["version"]},
    )
    assert response.status_code == 200, response.text

    assert _reload(db_session, dataset).feed_end_date == date(2027, 3, 31)


def test_deleting_feed_info_falls_back_to_calendar(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """feed_info が無くなれば、取り込み時と同じく calendar の範囲になる。"""
    row = _feed_info_row(client, dataset)
    client.patch(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}",
        json={"feed_end_date": "20271231", "version": row["version"]},
    )
    # 途中経過も確かめる（最終値だけだと、取り込み時の値のまま変わらなくても通ってしまう）
    assert _reload(db_session, dataset).feed_end_date == date(2027, 12, 31)
    row = _feed_info_row(client, dataset)
    response = client.delete(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}", params={"version": row["version"]}
    )
    assert response.status_code == 200, response.text

    current = _reload(db_session, dataset)
    assert (current.feed_start_date, current.feed_end_date) == (date(2026, 4, 1), date(2026, 9, 30))


def test_extending_period_rearms_the_expiry_warning(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """古い期限で警告済みでも、期限を延ばせば新しい期限について改めて警告対象になる。"""
    current = _reload(db_session, dataset)
    current.expiry_warning_sent_for_date = current.feed_end_date
    db_session.commit()
    assert dataset.id not in {
        d.id
        for d in feed_expiry_service.find_expiring_datasets(
            db_session, within_days=10_000, today=date(2026, 9, 1)
        )
    }

    row = _feed_info_row(client, dataset)
    client.patch(
        f"/api/datasets/{dataset.id}/feed-info/{row['pk']}",
        json={"feed_end_date": "20270331", "version": row["version"]},
    )

    db_session.expire_all()
    expiring = feed_expiry_service.find_expiring_datasets(
        db_session, within_days=10_000, today=date(2026, 9, 1)
    )
    assert dataset.id in {d.id for d in expiring}
