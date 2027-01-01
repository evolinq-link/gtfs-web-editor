"""バス停時刻表・マイ時刻表のテスト（コミュニティバス向け機能）。

`mini_feed_jp4` を使う。S1 を通る便は T1（07:00 発・記号なし）と
T2（24:50 発・▲「学校休業日運休」）の 2 便。どちらも route R1 / direction_id 0 /
service WEEKDAY（月〜金のみ → 「平日」ラベル）。
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.writer.timetable_excel import (
    render_my_timetable_excel,
    render_stop_timetable_excel,
)
from app.gtfs.writer.timetable_pdf import (
    PdfFontMissingError,
    render_my_timetable_pdf,
    render_stop_timetable_pdf,
)
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.models.gtfs.core import Route, Stop, StopTime, Trip
from app.models.gtfs.optional import Frequency
from app.services import import_service, timetable_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    # free プランでも使える一般機能であることを確認する意図で "free" にする
    project = make_project(db_session, name="時刻表", plan="free")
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
    login_as(db_client, db_session, username="viewer_timetable", role="viewer")
    return db_client


def url(dataset: Dataset, path: str) -> str:
    return f"/api/datasets/{dataset.id}/{path}"


def stop_pk_of(client: TestClient, dataset: Dataset, stop_id: str) -> int:
    items = client.get(url(dataset, "stops"), params={"stop_id": stop_id}).json()["items"]
    pk: int = items[0]["pk"]
    return pk


# =============================================================================
# サービス層
# =============================================================================
def test_get_stop_timetable_groups_by_route_direction_and_day(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")

    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    assert timetable.stop_id == "S1"
    assert len(timetable.groups) == 1
    group = timetable.groups[0]
    assert group.route_short_name == "R1" or group.route_long_name
    assert group.direction_id == 0
    assert group.headsign == "中央病院（市役所経由）"

    assert len(group.day_patterns) == 1
    pattern = group.day_patterns[0]
    assert pattern.label == "平日"

    hours = {block.hour: block.departures for block in pattern.hours}
    assert 7 in hours and hours[7][0].minute == 0
    assert hours[7][0].note_symbol is None
    # 24:50 → hour 24 分 50（24 時間超をそのまま保つ）
    assert 24 in hours and hours[24][0].minute == 50
    assert hours[24][0].note_symbol == "▲"

    assert group.notes == [timetable_service.TimetableNote(symbol="▲", text="学校休業日運休")]


def test_frequency_timetable_uses_stop_offset_and_exclusive_end(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    stop_pk = stop_pk_of(client, dataset, "S2")
    trip = db_session.scalar(
        select(Trip).where(Trip.dataset_id == dataset.id, Trip.trip_id == "T1")
    )
    assert trip is not None
    db_session.add_all(
        [
            Frequency(
                dataset_id=dataset.id,
                trip_pk=trip.pk,
                start_time=28800,
                end_time=30000,
                headway_secs=600,
                exact_times=1,
            ),
            Frequency(
                dataset_id=dataset.id,
                trip_pk=trip.pk,
                start_time=32400,
                end_time=36000,
                headway_secs=450,
                exact_times=0,
            ),
        ]
    )
    db_session.flush()

    pattern = (
        timetable_service.get_stop_timetable(db_session, dataset, stop_pk).groups[0].day_patterns[0]
    )
    assert [(block.hour, [d.minute for d in block.departures]) for block in pattern.hours] == [
        (8, [5, 15]),
        (25, [0]),
    ]
    assert pattern.headways == [timetable_service.HeadwayPeriod("09:05:00", "10:05:00", 450)]


def test_get_stop_timetable_unknown_stop_is_not_found(
    db_session: Session, dataset: Dataset
) -> None:
    from app.errors import NotFoundError

    with pytest.raises(NotFoundError):
        timetable_service.get_stop_timetable(db_session, dataset, 999_999)


def test_stop_with_no_departures_has_no_groups(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    # S2 も便が通るが、S3（終点）は上り方向の乗車がない設計ではない ―
    # ここでは「実在するが便が無い」状況を作るため、削除済み扱いにせず
    # 素直に stops のうち便が乗り入れない ST（親駅・location_type=1）を使う
    stop_pk = stop_pk_of(client, dataset, "ST")

    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    assert timetable.groups == []


def test_trips_split_across_route_ids_merge_by_display_name(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    """同じ路線名で route_id だけ分かれているフィードでも 1 系統にまとめる。

    実データで見つかった不具合の再現テスト: GTFS-JP の一部フィードは
    1 本の路線を便ごとに別の route_id で登録する（系統000526〜000532が
    すべて同じ `route_long_name` を持つ、等）。`route_pk` でグループ化すると
    利用者からは同じ路線に見えるものがバラバラの表になり、マイ時刻表で
    「一部の時間帯しか出ない」ように見えてしまっていた。
    """
    stop_pk = stop_pk_of(client, dataset, "S1")
    original_route = db_session.scalars(
        select(Route).where(Route.dataset_id == dataset.id, Route.route_id == "R1")
    ).one()
    original_trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == dataset.id, Trip.trip_id == "T1")
    ).one()

    # 同じ表示名（route_short_name）を持つが route_id が別の路線を追加する
    other_route = Route(
        dataset_id=dataset.id,
        route_id="R1-VARIANT",
        route_short_name=original_route.route_short_name,
        route_long_name=original_route.route_long_name,
        route_type=original_route.route_type,
    )
    db_session.add(other_route)
    db_session.flush()

    other_trip = Trip(
        dataset_id=dataset.id,
        trip_id="T1-VARIANT",
        route_pk=other_route.pk,
        service_pk=original_trip.service_pk,
        direction_id=original_trip.direction_id,
        trip_headsign=original_trip.trip_headsign,
    )
    db_session.add(other_trip)
    db_session.flush()

    db_session.add(
        StopTime(
            trip_pk=other_trip.pk,
            stop_sequence=1,
            stop_pk=stop_pk,
            arrival_time=8 * 3600,
            departure_time=8 * 3600,
        )
    )
    db_session.commit()

    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    # 2 つの route_id が 1 つの区画にまとまる
    assert len(timetable.groups) == 1
    group = timetable.groups[0]
    assert sorted(group.route_pks) == sorted([original_route.pk, other_route.pk])

    hours = {block.hour for pattern in group.day_patterns for block in pattern.hours}
    assert 7 in hours  # 元からある T1（07:00）
    assert 8 in hours  # 追加した便（08:00）が同じ表に出る


def test_route_display_name_falls_back_to_route_id(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    """route_short_name / route_long_name が両方とも空でも「路線不明」にしない。

    実データで見つかった不具合の再現テスト: マイ時刻表で系統名が
    「路線不明」と出ていたが、その路線には route_short_name /
    route_long_name のどちらも設定されていなかった（route_id はある）。
    `route_display_name` は route_id へ落ちるので、フロント側の
    `groupLabel` はこれを使えば「路線不明」を出さずに済む。
    """
    stop_pk = stop_pk_of(client, dataset, "S1")
    route = db_session.scalars(
        select(Route).where(Route.dataset_id == dataset.id, Route.route_id == "R1")
    ).one()
    route.route_short_name = None
    route.route_long_name = None
    db_session.commit()

    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    assert len(timetable.groups) == 1
    group = timetable.groups[0]
    assert group.route_short_name is None
    assert group.route_long_name is None
    assert group.route_display_name == "R1"


def test_day_pattern_label_variants() -> None:
    from app.models.gtfs.core import Calendar

    def cal(**flags: int) -> Calendar:
        base = dict.fromkeys(timetable_service.DAY_NAMES, 0)
        base.update(flags)
        return Calendar(service_pk=1, dataset_id=1, start_date=None, end_date=None, **base)

    assert timetable_service.day_pattern_label(None) == "個別日程"
    assert (
        timetable_service.day_pattern_label(
            cal(monday=1, tuesday=1, wednesday=1, thursday=1, friday=1)
        )
        == "平日"
    )
    assert timetable_service.day_pattern_label(cal(saturday=1)) == "土曜"
    assert timetable_service.day_pattern_label(cal(sunday=1)) == "日曜"
    assert timetable_service.day_pattern_label(cal(saturday=1, sunday=1)) == "土曜・日曜"
    every_day = dict.fromkeys(timetable_service.DAY_NAMES, 1)
    assert timetable_service.day_pattern_label(cal(**every_day)) == "毎日"


# =============================================================================
# API
# =============================================================================
def test_timetable_api_returns_grouped_json(client: TestClient, dataset: Dataset) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")

    response = client.get(url(dataset, f"stops/{stop_pk}/timetable"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stop_id"] == "S1"
    assert len(body["groups"]) == 1
    assert body["groups"][0]["day_patterns"][0]["label"] == "平日"


def test_timetable_pdf_downloads(client: TestClient, dataset: Dataset) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")

    response = client.get(url(dataset, f"stops/{stop_pk}/timetable.pdf"))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content[:4] == b"%PDF"


@pytest.mark.parametrize(
    ("stop_id", "expected"),
    [
        ("停留所1", "停留所1"),
        ('a"b', 'a"b'),
        ("a\r\nb", "ab"),
    ],
)
def test_timetable_download_filename_is_rfc5987_safe(
    client: TestClient,
    dataset: Dataset,
    db_session: Session,
    stop_id: str,
    expected: str,
) -> None:
    stop = db_session.scalars(
        select(Stop).where(Stop.dataset_id == dataset.id, Stop.stop_id == "S1")
    ).one()
    stop.stop_id = stop_id
    db_session.commit()

    for extension in ("pdf", "xlsx"):
        response = client.get(url(dataset, f"stops/{stop.pk}/timetable.{extension}"))
        assert response.status_code == 200, response.text
        disposition = response.headers["content-disposition"]
        assert "\r" not in disposition
        assert "\n" not in disposition
        assert 'filename="' in disposition
        assert "filename*=UTF-8''" in disposition
        encoded = disposition.split("filename*=UTF-8''", 1)[1]
        assert unquote(encoded) == f"timetable_{expected}.{extension}"


def test_timetable_pdf_escapes_data_markup(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    stop = db_session.scalars(
        select(Stop).where(Stop.dataset_id == dataset.id, Stop.stop_id == "S1")
    ).one()
    route = db_session.scalars(
        select(Route).where(Route.dataset_id == dataset.id, Route.route_id == "R1")
    ).one()
    trip = db_session.scalars(
        select(Trip).where(Trip.dataset_id == dataset.id, Trip.trip_id == "T1")
    ).one()
    stop.stop_name = "駅<b>前"
    route.route_short_name = "A&B"
    route.route_long_name = None
    trip.trip_headsign = "x</para>"
    trip.jp_trip_desc = 'A&B <img src="x"/>'
    trip.jp_trip_desc_symbol = "<b>"
    db_session.commit()

    response = client.get(url(dataset, f"stops/{stop.pk}/timetable.pdf"))
    assert response.status_code == 200, response.text

    group_key = client.get(url(dataset, f"stops/{stop.pk}/timetable")).json()["groups"][0][
        "group_key"
    ]
    response = client.post(
        url(dataset, "my-timetable/pdf"),
        json={
            "title": 'A&B <img src="x"/>',
            "items": [{"stop_pk": stop.pk, "group_key": group_key}],
        },
    )
    assert response.status_code == 200, response.text


def test_paragraph_escapes_ampersand_and_returns_plain_text() -> None:
    from app.gtfs.writer import timetable_pdf as module

    module._ensure_font_registered()
    paragraph = module._paragraph("A&B", module._styles()["label"])
    assert paragraph.getPlainText() == "A&B"


def test_my_timetable_pdf_combines_multiple_stops(client: TestClient, dataset: Dataset) -> None:
    s1 = stop_pk_of(client, dataset, "S1")
    s3 = stop_pk_of(client, dataset, "S3")
    group_key = client.get(url(dataset, f"stops/{s1}/timetable")).json()["groups"][0]["group_key"]

    response = client.post(
        url(dataset, "my-timetable/pdf"),
        json={
            "title": "わたしの時刻表",
            "items": [
                {"stop_pk": s1, "group_key": group_key},
                {"stop_pk": s3, "group_key": group_key},
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert response.content[:4] == b"%PDF"


def test_my_timetable_rejects_unknown_group_key(client: TestClient, dataset: Dataset) -> None:
    s1 = stop_pk_of(client, dataset, "S1")

    response = client.post(
        url(dataset, "my-timetable/pdf"),
        json={"items": [{"stop_pk": s1, "group_key": "no-such-group"}]},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_timetable_excel_downloads(client: TestClient, dataset: Dataset) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")

    response = client.get(url(dataset, f"stops/{stop_pk}/timetable.xlsx"))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    # .xlsx は zip 圧縮されている
    assert response.content[:2] == b"PK"


def test_my_timetable_excel_combines_multiple_stops(client: TestClient, dataset: Dataset) -> None:
    s1 = stop_pk_of(client, dataset, "S1")
    s3 = stop_pk_of(client, dataset, "S3")
    group_key = client.get(url(dataset, f"stops/{s1}/timetable")).json()["groups"][0]["group_key"]

    response = client.post(
        url(dataset, "my-timetable/xlsx"),
        json={
            "title": "わたしの時刻表",
            "items": [
                {"stop_pk": s1, "group_key": group_key},
                {"stop_pk": s3, "group_key": group_key},
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert response.content[:2] == b"PK"


# =============================================================================
# PDF レンダラ単体（フォント欠落の扱い）
# =============================================================================
def test_render_stop_timetable_pdf_produces_bytes(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")
    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    pdf_bytes = render_stop_timetable_pdf(
        timetable, generated_on=date(2026, 4, 1), revision_label="2026年4月ダイヤ改正"
    )

    assert pdf_bytes[:4] == b"%PDF"


def test_render_my_timetable_pdf_with_no_items(monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_bytes = render_my_timetable_pdf(
        "タイトル", [], generated_on=date(2026, 4, 1), revision_label=None
    )
    assert pdf_bytes[:4] == b"%PDF"


def test_pdf_font_missing_error_is_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.gtfs.writer import timetable_pdf as module

    monkeypatch.setattr(module, "_registered", False)
    monkeypatch.setattr(module, "_FONT_CANDIDATES", (Path("/nonexistent/font.ttf"),))

    with pytest.raises(PdfFontMissingError):
        module._ensure_font_registered()


# =============================================================================
# Excel レンダラ単体
# =============================================================================
def test_render_stop_timetable_excel_produces_bytes(
    db_session: Session, dataset: Dataset, client: TestClient
) -> None:
    stop_pk = stop_pk_of(client, dataset, "S1")
    timetable = timetable_service.get_stop_timetable(db_session, dataset, stop_pk)

    excel_bytes = render_stop_timetable_excel(
        timetable, generated_on=date(2026, 4, 1), revision_label="2026年4月ダイヤ改正"
    )

    assert excel_bytes[:2] == b"PK"


def test_render_my_timetable_excel_with_no_items() -> None:
    excel_bytes = render_my_timetable_excel(
        "タイトル", [], generated_on=date(2026, 4, 1), revision_label=None
    )
    assert excel_bytes[:2] == b"PK"


def test_timetable_excel_writes_formula_like_title_as_string() -> None:
    excel_bytes = render_my_timetable_excel(
        "=1+1", [], generated_on=date(2026, 4, 1), revision_label=None
    )
    workbook = openpyxl.load_workbook(io.BytesIO(excel_bytes))
    cell = workbook.active.cell(row=1, column=1)
    assert cell.value == "=1+1"
    assert cell.data_type == "s"
