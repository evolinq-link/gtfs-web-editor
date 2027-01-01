"""運行日の合成のテスト（API 設計 6-5 / 設計書 D-7）。

**運行日の判定をサーバ 1 箇所に置く**という設計判断を守るためのテスト。
ここが崩れると、画面の表示と Export の運行日が食い違う。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.errors import AppError
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import calendar_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="運行日 API")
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
    login_as(db_client, db_session, username="viewer_cal", role="viewer")
    return db_client


def service_pk(client: TestClient, dataset: Dataset) -> int:
    body = client.get(f"/api/datasets/{dataset.id}/services").json()
    return body["items"][0]["pk"]


# =============================================================================
# 期間指定の検証
# =============================================================================
def test_range_is_required() -> None:
    """期間を省略できない（全期間展開で数千件返るのを防ぐ）。"""
    with pytest.raises(AppError):
        calendar_service.parse_range(None, "20260430")


def test_range_rejects_reversed_order() -> None:
    with pytest.raises(AppError):
        calendar_service.parse_range("20260430", "20260401")


def test_range_rejects_too_long_span() -> None:
    with pytest.raises(AppError) as exc_info:
        calendar_service.parse_range("20260101", "20280101")

    assert exc_info.value.details["max_days"] == calendar_service.MAX_RANGE_DAYS


def test_range_accepts_one_year() -> None:
    start, end = calendar_service.parse_range("20260401", "20270331")

    assert start == date(2026, 4, 1)
    assert end == date(2027, 3, 31)


# =============================================================================
# services の詳細
# =============================================================================
def test_service_detail_includes_calendar_and_dates(client: TestClient, dataset: Dataset) -> None:
    pk = service_pk(client, dataset)

    response = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail")

    assert response.status_code == 200
    body = response.json()
    assert body["service_id"] == "WEEKDAY"
    # calendar と calendar_dates の和集合から作られる（設計書 D-7）
    assert body["source"] == "both"
    assert body["calendar"]["monday"] == 1
    assert body["calendar"]["saturday"] == 0
    assert body["calendar"]["start_date"] == "20260401"
    assert len(body["calendar_dates"]) == 2
    assert body["trip_count"] == 2


def test_service_detail_404_for_unknown(client: TestClient, dataset: Dataset) -> None:
    assert client.get(f"/api/datasets/{dataset.id}/services/99999999/detail").status_code == 404


# =============================================================================
# 運行日の展開
# =============================================================================
def test_effective_dates_expands_weekdays(client: TestClient, dataset: Dataset) -> None:
    pk = service_pk(client, dataset)

    response = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": "20260406", "to": "20260412"},
    )

    assert response.status_code == 200
    body = response.json()
    # 2026-04-06 は月曜。平日 5 日が運行日
    assert body["dates"] == [
        "20260406",
        "20260407",
        "20260408",
        "20260409",
        "20260410",
    ]
    assert body["count"] == 5


def test_effective_dates_applies_removed_exception(client: TestClient, dataset: Dataset) -> None:
    """`exception_type=2` は運休。曜日設定より強い。"""
    pk = service_pk(client, dataset)
    detail = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail").json()
    removed = [item["date"] for item in detail["calendar_dates"] if item["exception_type"] == 2]
    assert removed, "fixture に運休日が無い"

    target = removed[0]
    response = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": target, "to": target},
    )

    body = response.json()
    assert target not in body["dates"]


def test_effective_dates_applies_added_exception(client: TestClient, dataset: Dataset) -> None:
    """`exception_type=1` は運行。**calendar の期間外でも追加する。**

    祝日ダイヤのように「calendar を持たず追加日だけの service」が実在するため、
    期間で先に絞り込む実装だと 1 日も返らなくなる。
    """
    pk = service_pk(client, dataset)
    detail = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail").json()
    added = [item["date"] for item in detail["calendar_dates"] if item["exception_type"] == 1]
    assert added, "fixture に追加日が無い"

    target = added[0]
    response = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": target, "to": target},
    )

    body = response.json()
    assert target in body["dates"]
    assert any(item["date"] == target for item in body["added"])


def test_added_date_outside_calendar_period_is_included(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    pk = service_pk(client, dataset)
    # calendar の期間（20260401-20260930）より後の日を追加日として入れる
    db_session.execute(
        text(
            "INSERT INTO calendar_dates "
            "(service_pk, dataset_id, date, exception_type, extra_fields) "
            "VALUES (:pk, :ds, DATE '2026-12-31', 1, '{}')"
        ),
        {"pk": pk, "ds": dataset.id},
    )
    db_session.commit()

    body = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": "20261225", "to": "20270105"},
    ).json()

    assert "20261231" in body["dates"]


def test_effective_dates_reports_only_meaningful_exclusions(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """運行日でない日への運休指定は `excluded` に並べない。

    並べると土日の運休指定で一覧が埋まり、本当に確認したい「平日を運休にした日」
    が埋もれる。
    """
    pk = service_pk(client, dataset)
    # 土曜（もともと運休）に運休指定を入れる
    db_session.execute(
        text(
            "INSERT INTO calendar_dates "
            "(service_pk, dataset_id, date, exception_type, extra_fields) "
            "VALUES (:pk, :ds, DATE '2026-04-11', 2, '{}')"
        ),
        {"pk": pk, "ds": dataset.id},
    )
    db_session.commit()

    body = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": "20260406", "to": "20260412"},
    ).json()

    assert "20260411" not in body["dates"]
    assert all(item["date"] != "20260411" for item in body["excluded"])


def test_effective_dates_requires_range(client: TestClient, dataset: Dataset) -> None:
    pk = service_pk(client, dataset)

    response = client.get(f"/api/datasets/{dataset.id}/services/{pk}/effective-dates")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_effective_dates_rejects_long_range(client: TestClient, dataset: Dataset) -> None:
    pk = service_pk(client, dataset)

    response = client.get(
        f"/api/datasets/{dataset.id}/services/{pk}/effective-dates",
        params={"from": "20260101", "to": "20280101"},
    )

    assert response.status_code == 422
