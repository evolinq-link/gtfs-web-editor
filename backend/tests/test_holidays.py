"""祝日の一括設定（運行日の例外 / 要件12・要件24）。

**この機能の値打ちは「年 16 日 × 2 運行日 を手で入れなくて済む」ことにある。**
テストもその筋で書く: 期間を渡す → 何が入るか見える → 平日ダイヤは運休・
休日ダイヤは追加運行が 1 回で入る。

外部の出どころ（内閣府 CSV）はテストで叩かない。**取得の口だけ差し替える。**
ネットワークに依存したテストは、落ちたときに「こちらの誤り」か「相手の都合」か
分からなくなる。取得できない場合の振る舞いも、同じ口を失敗させて確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.errors import DownloadFailedError
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.services import holiday_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db

# 内閣府 CSV と同じ形（Shift_JIS / `YYYY/M/D` / 見出し行あり）
CSV_BODY = (
    "国民の祝日・休日月日,国民の祝日・休日名称\n"
    "2026/1/1,元日\n"
    "2026/1/12,成人の日\n"
    "2026/2/11,建国記念の日\n"
    "2026/5/3,憲法記念日\n"
    "2026/5/4,みどりの日\n"
    "2026/5/5,こどもの日\n"
    "2026/5/6,休日\n"
    "2027/1/1,元日\n"
).encode("cp932")


@pytest.fixture(autouse=True)
def holiday_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """祝日表の取得を差し替える（外部へ出ない）。"""
    holiday_service.clear_cache()
    monkeypatch.setattr(holiday_service, "fetch_text", lambda url, *, max_bytes, **kwargs: CSV_BODY)
    yield
    holiday_service.clear_cache()


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="祝日")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project, tmp_path: Path) -> Dataset:
    item = Dataset(project_id=project.id, name="祝日設定", source_type="upload", status="ready")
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
    login_as(db_client, db_session, username="editor_holiday", role="editor")
    return db_client


def service_pks(client: TestClient, dataset: Dataset) -> list[int]:
    rows = client.get(f"/api/datasets/{dataset.id}/services").json()["items"]
    return [int(row["pk"]) for row in rows]


# =============================================================================
# 一覧（当てる前に見せる）
# =============================================================================
def test_holidays_are_listed_with_names(client: TestClient, dataset: Dataset) -> None:
    """**当てる前に何が入るか見せる。** 日付と名前を返す。"""
    body = client.get(
        f"/api/datasets/{dataset.id}/holidays",
        params={"from": "20260101", "to": "20260531"},
    ).json()

    dates = [item["date"] for item in body["items"]]
    assert dates == [
        "20260101",
        "20260112",
        "20260211",
        "20260503",
        "20260504",
        "20260505",
        "20260506",
    ]
    assert body["items"][0]["name"] == "元日"
    assert {item["kind"] for item in body["items"]} == {"holiday"}


def test_year_end_is_opt_in(client: TestClient, dataset: Dataset) -> None:
    """年末年始は**法定祝日ではない**ので、頼まれたときだけ足す。"""
    params = {"from": "20261201", "to": "20270131"}

    without = client.get(f"/api/datasets/{dataset.id}/holidays", params=params).json()
    assert [item["date"] for item in without["items"]] == ["20270101"]

    with_year_end = client.get(
        f"/api/datasets/{dataset.id}/holidays", params={**params, "include_year_end": True}
    ).json()
    dates = [item["date"] for item in with_year_end["items"]]
    assert dates == ["20261229", "20261230", "20261231", "20270101", "20270102", "20270103"]

    # **1/1 は「元日」のまま。** 年末年始で名前を上書きすると何の日か分からない
    new_year = next(item for item in with_year_end["items"] if item["date"] == "20270101")
    assert new_year["name"] == "元日"
    assert new_year["kind"] == "holiday"


def test_viewer_can_look_but_not_apply(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """閲覧者は「何が入るか」までは見られる（当てるのは editor 以上）。"""
    login_as(db_client, db_session, username="viewer_holiday", role="viewer")

    assert (
        db_client.get(
            f"/api/datasets/{dataset.id}/holidays",
            params={"from": "20260101", "to": "20261231"},
        ).status_code
        == 200
    )
    assert (
        db_client.post(
            f"/api/datasets/{dataset.id}/holiday-exceptions",
            json={"from": "20260101", "to": "20261231", "closed_service_pk": 1},
        ).status_code
        == 403
    )


# =============================================================================
# 取得できないとき
# =============================================================================
def test_unavailable_source_is_not_zero_holidays(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**取得失敗を「祝日なし」にしない**（運休のはずの日が運行のまま出る）。"""
    holiday_service.clear_cache()

    def explode(url: str, *, max_bytes: int, **kwargs: object) -> bytes:
        raise DownloadFailedError("届かない", url=url)

    monkeypatch.setattr(holiday_service, "fetch_text", explode)

    response = client.get(
        f"/api/datasets/{dataset.id}/holidays",
        params={"from": "20260101", "to": "20261231"},
    )

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "HOLIDAY_SOURCE_UNAVAILABLE"
    # **内部の URL を外へ出さない**（要件39）
    assert "cao.go.jp" not in response.text


def test_broken_format_is_not_zero_holidays(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """形式が変わって 0 行になった場合も失敗として扱う。"""
    holiday_service.clear_cache()
    monkeypatch.setattr(
        holiday_service, "fetch_text", lambda url, *, max_bytes, **kwargs: b"<html>error</html>"
    )

    response = client.get(
        f"/api/datasets/{dataset.id}/holidays",
        params={"from": "20260101", "to": "20261231"},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "HOLIDAY_SOURCE_UNAVAILABLE"


# =============================================================================
# 反映（2 つの運行日へ同時に）
# =============================================================================
def test_applies_to_two_services_at_once(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**平日ダイヤは運休(2)、休日ダイヤは追加運行(1)を 1 回で。**

    片方だけ入ると、その日はどちらのダイヤも走らない（または二重に走る）。
    """
    weekday = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "平日"},
    )
    assert weekday.status_code == 201, weekday.text
    holiday_service_row = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "休日"},
    )
    assert holiday_service_row.status_code == 201, holiday_service_row.text

    closed_pk = weekday.json()["pk"]
    open_pk = holiday_service_row.json()["pk"]

    applied = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={
            "from": "20260101",
            "to": "20260531",
            "closed_service_pk": closed_pk,
            "open_service_pk": open_pk,
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert len(body["dates"]) == 7
    assert [item["exception_type"] for item in body["services"]] == [2, 1]

    closed = client.get(f"/api/datasets/{dataset.id}/services/{closed_pk}/detail").json()
    opened = client.get(f"/api/datasets/{dataset.id}/services/{open_pk}/detail").json()

    assert {item["date"] for item in closed["calendar_dates"]} == {
        "20260101",
        "20260112",
        "20260211",
        "20260503",
        "20260504",
        "20260505",
        "20260506",
    }
    assert {item["exception_type"] for item in closed["calendar_dates"]} == {2}
    assert {item["exception_type"] for item in opened["calendar_dates"]} == {1}


def test_applying_twice_does_not_duplicate(client: TestClient, dataset: Dataset) -> None:
    """**同じ操作を 2 回しても増えない**（UPSERT）。押し直せる操作にする。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "平日2"},
    )
    pk = created.json()["pk"]
    payload = {"from": "20260101", "to": "20260531", "closed_service_pk": pk}

    client.post(f"/api/datasets/{dataset.id}/holiday-exceptions", json=payload)
    client.post(f"/api/datasets/{dataset.id}/holiday-exceptions", json=payload)

    detail = client.get(f"/api/datasets/{dataset.id}/services/{pk}/detail").json()
    assert len(detail["calendar_dates"]) == 7


def test_one_service_is_enough(client: TestClient, dataset: Dataset) -> None:
    """休日ダイヤを持たない事業者のために、片方だけの指定も許す。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "平日のみ"},
    )
    pk = created.json()["pk"]

    applied = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={"from": "20260101", "to": "20260131", "closed_service_pk": pk},
    )

    assert applied.status_code == 200
    assert len(applied.json()["services"]) == 1


def test_both_omitted_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**両方省略は誤操作。** 何も起きない操作を成功として返さない。"""
    response = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={"from": "20260101", "to": "20260131"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_same_service_for_both_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """同じ運行日を運休かつ追加運行にはできない（後から書いた方が勝つだけ）。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "両方"},
    )
    pk = created.json()["pk"]

    response = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={
            "from": "20260101",
            "to": "20260131",
            "closed_service_pk": pk,
            "open_service_pk": pk,
        },
    )

    assert response.status_code == 422


def test_no_holidays_in_range_is_reported(client: TestClient, dataset: Dataset) -> None:
    """**0 件を成功にしない。** 「入れたのに何も入っていない」を作らない。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "空期間"},
    )
    pk = created.json()["pk"]

    response = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={"from": "20260301", "to": "20260331", "closed_service_pk": pk},
    )

    assert response.status_code == 422


def test_readonly_dataset_is_rejected(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """読み取り専用の Dataset には入れない（要件16 の系）。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "凍結"},
    )
    pk = created.json()["pk"]

    dataset.is_readonly = True
    db_session.commit()

    response = client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={"from": "20260101", "to": "20260131", "closed_service_pk": pk},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_READONLY"


def test_applying_holidays_is_audited(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """まとめて入れた操作も監査ログに残る（要件44）。"""
    created = client.post(
        f"/api/datasets/{dataset.id}/services",
        json={"service_id": "監査"},
    )
    pk = created.json()["pk"]

    client.post(
        f"/api/datasets/{dataset.id}/holiday-exceptions",
        json={"from": "20260101", "to": "20260131", "closed_service_pk": pk},
    )

    summaries = (
        db_session.execute(
            text(
                "SELECT summary FROM audit_logs "
                "WHERE dataset_id = :ds AND entity_type = 'calendar_dates' "
                "ORDER BY id DESC"
            ),
            {"ds": dataset.id},
        )
        .scalars()
        .all()
    )

    assert summaries, "例外日の一括登録が監査ログに残っていない"
    assert "監査" in summaries[0]


# =============================================================================
# カレンダー表示（日ごとの運行日と路線）
# =============================================================================
def test_calendar_overview_shows_routes_per_day(client: TestClient, dataset: Dataset) -> None:
    """**その日に走る路線を日ごとに返す**（UI 設計 3-2）。

    カレンダーは 2 か月ぶんを一度に描くので、1 回の応答で全日を返す。
    """
    detail = client.get(f"/api/datasets/{dataset.id}/services").json()["items"][0]
    calendar = client.get(f"/api/datasets/{dataset.id}/services/{detail['pk']}/detail").json()[
        "calendar"
    ]
    start = calendar["start_date"]

    body = client.get(
        f"/api/datasets/{dataset.id}/calendar-overview",
        params={"from": start, "to": start},
    ).json()

    assert len(body["days"]) == 1
    day = body["days"][0]
    assert day["date"] == start
    assert day["services"], "運行しているはずの日に運行日が 1 つも出ていない"
    assert day["services"][0]["state"] == "calendar"
    assert day["routes"], "その日に走る路線が出ていない"
    assert day["routes"][0]["name"]
    assert day["trip_count"] > 0
    # 運行日の一覧（画面上部で対象を選ぶために使う）
    assert body["services"][0]["service_id"] == detail["service_id"]


def test_calendar_overview_reflects_exceptions(client: TestClient, dataset: Dataset) -> None:
    """例外で運休にした日は**空の配列**で返る（運休を空欄と混ぜない）。"""
    service = client.get(f"/api/datasets/{dataset.id}/services").json()["items"][0]
    calendar = client.get(f"/api/datasets/{dataset.id}/services/{service['pk']}/detail").json()[
        "calendar"
    ]
    target = calendar["start_date"]

    added = client.post(
        f"/api/datasets/{dataset.id}/services/{service['pk']}/calendar-dates",
        json={"version": service["version"], "dates": [{"date": target, "exception_type": 2}]},
    )
    assert added.status_code == 200, added.text

    body = client.get(
        f"/api/datasets/{dataset.id}/calendar-overview",
        params={"from": target, "to": target},
    ).json()

    assert body["days"][0]["services"] == []
    assert body["days"][0]["routes"] == []
    assert body["days"][0]["trip_count"] == 0


def test_calendar_overview_counts_added_exception(client: TestClient, dataset: Dataset) -> None:
    """曜日設定の外でも、例外(1)で運行する日は `added` として出る。"""
    service = client.get(f"/api/datasets/{dataset.id}/services").json()["items"][0]
    detail = client.get(f"/api/datasets/{dataset.id}/services/{service['pk']}/detail").json()
    # 期間の外の日（曜日設定では運行しない）
    outside = "20991231"

    client.post(
        f"/api/datasets/{dataset.id}/services/{service['pk']}/calendar-dates",
        json={"version": detail["version"], "dates": [{"date": outside, "exception_type": 1}]},
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/calendar-overview",
        params={"from": outside, "to": outside},
    ).json()

    assert body["days"][0]["services"][0]["state"] == "added"
    assert body["days"][0]["routes"], "例外で運行する日にも路線を出す"


def test_calendar_overview_rejects_a_huge_range(client: TestClient, dataset: Dataset) -> None:
    """**期間の上限を課す。** 100 年分を 1 回で描かせない。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/calendar-overview",
        params={"from": "20000101", "to": "20991231"},
    )

    assert response.status_code == 422
    # 上限は `parse_range` が課す（他の運行日 API と同じ 366 日）
    assert response.json()["error"]["details"]["max_days"] == 366


def test_calendar_overview_lists_routes_for_filtering(client: TestClient, dataset: Dataset) -> None:
    """**路線で絞るための選択肢を返す**（UI 設計 3-2）。

    選択肢を日ごとの結果から作ると、表示中の 2 か月に走らない路線が選べず、
    月を送るたびに増減する。Dataset にある路線（便を持つもの）を返す。

    日ごとの路線には `service_pks` を付ける。路線で絞ったときに「その日その路線を
    動かしている運行日」だけを示すために要る。
    """
    service = client.get(f"/api/datasets/{dataset.id}/services").json()["items"][0]
    calendar = client.get(f"/api/datasets/{dataset.id}/services/{service['pk']}/detail").json()[
        "calendar"
    ]

    body = client.get(
        f"/api/datasets/{dataset.id}/calendar-overview",
        params={"from": calendar["start_date"], "to": calendar["start_date"]},
    ).json()

    assert body["routes"], "路線の選択肢が空"
    assert body["routes"][0]["name"]
    assert body["routes"][0]["trip_count"] > 0

    day_route = body["days"][0]["routes"][0]
    assert day_route["service_pks"] == [service["pk"]]
