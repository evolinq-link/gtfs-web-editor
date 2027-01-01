"""路線ごとの運賃表を Excel で出し入れする(貼り付け取り込みに代わる導線)。

**Export した表がそのまま Import できること**が値打ちの中心である。見出しは
停留所名(停車順)、マスはいまの運賃。読めなかったものを黙って捨てないことも
貼り付け取り込みと同じ重点で確かめる。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.models.gtfs.core import Stop
from app.models.gtfs.optional import FareAttribute, FareRule
from app.services import fare_excel_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="運賃表(Excel)")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project, tmp_path: Path) -> Dataset:
    item = Dataset(
        project_id=project.id, name="運賃表 Excel 取り込み", source_type="upload", status="ready"
    )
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
    login_as(db_client, db_session, username="editor_excel", role="editor")
    return db_client


def route_and_stops(client: TestClient, dataset: Dataset) -> tuple[int, list[dict[str, Any]]]:
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])
    stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]
    return route_pk, stops


def build_workbook(names: list[str], prices: list[list[str]]) -> bytes:
    """`fares/excel/export` と同じ形(1 行目・1 列目に停留所名)の .xlsx を作る。"""
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for col, name in enumerate(names, start=2):
        sheet.cell(row=1, column=col, value=name)
    for row, (name, values) in enumerate(zip(names, prices, strict=True), start=2):
        sheet.cell(row=row, column=1, value=name)
        for col, value in enumerate(values, start=2):
            if value != "":
                sheet.cell(row=row, column=col, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


EXCEL_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def upload(
    client: TestClient, dataset: Dataset, path: str, *, route_pk: int, content: bytes, **form: Any
) -> Any:
    return client.post(
        f"/api/datasets/{dataset.id}/fares/excel/{path}",
        data={"route_pk": route_pk, **form},
        files={"file": ("fares.xlsx", content, EXCEL_MEDIA_TYPE)},
    )


# =============================================================================
# 出力
# =============================================================================
def test_export_lists_stops_in_stop_order(client: TestClient, dataset: Dataset) -> None:
    """**見出しは停車順の停留所名。** 紙の運賃表と同じ形で開ける。"""
    route_pk, stops = route_and_stops(client, dataset)

    response = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": route_pk}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    sheet = workbook.active
    assert sheet is not None
    header = [sheet.cell(row=1, column=col).value for col in range(2, len(stops) + 2)]
    assert header == [stop["stop_name"] for stop in stops]
    first_column = [sheet.cell(row=row, column=1).value for row in range(2, len(stops) + 2)]
    assert first_column == [stop["stop_name"] for stop in stops]


def test_export_prefills_existing_fares(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**いまの運賃を埋めて出す。** ゼロから打たせない。"""
    route_pk, stops = route_and_stops(client, dataset)
    for stop in stops:
        client.put(
            f"/api/datasets/{dataset.id}/fares/zones/assign",
            json={"zone_id": stop["stop_id"], "stop_pks": [stop["pk"]]},
        )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [
                {
                    "origin_id": stops[0]["stop_id"],
                    "destination_id": stops[1]["stop_id"],
                    "price": 210,
                }
            ],
            "route_pk": route_pk,
        },
    )

    response = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": route_pk}
    )
    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    sheet = workbook.active
    assert sheet is not None
    # 1 行目・1 列目が見出しなので、1 組目は (row=2, col=3)
    assert sheet.cell(row=2, column=3).value == 210


def test_export_unknown_route_is_404(client: TestClient, dataset: Dataset) -> None:
    response = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": 999_999}
    )
    assert response.status_code == 404


def test_export_refuses_too_many_stops(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**ゾーン運賃表の画面と同じ上限で切る。** 切り詰めた表を出すと、Import し直した
    ときに切り詰められた分の運賃が消える(要件16 の系)。"""
    monkeypatch.setattr(fare_excel_service, "MAX_STOPS", 1)
    route_pk, _ = route_and_stops(client, dataset)

    response = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": route_pk}
    )
    assert response.status_code == 422


# =============================================================================
# 読み取り(書き込まない)
# =============================================================================
def test_preview_reads_the_exported_shape(client: TestClient, dataset: Dataset) -> None:
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["", "210"], ["210", ""]])

    before = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()

    response = upload(client, dataset, "preview", route_pk=route_pk, content=content)
    assert response.status_code == 200, response.text
    result = response.json()

    prices = {
        (item["origin_id"], item["destination_id"]): item["price"] for item in result["entries"]
    }
    assert prices[(stops[0]["stop_id"], stops[1]["stop_id"])] == "210"
    assert prices[(stops[1]["stop_id"], stops[0]["stop_id"])] == "210"

    # **まだ何も書いていない**(取り込み時のゾーンがそのまま)
    after = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    assert after["zones"] == before["zones"]
    assert after["entries"] == before["entries"]


def test_preview_ignores_the_diagonal(client: TestClient, dataset: Dataset) -> None:
    """**同じ停留所どうしの組は作らない。** 0 距離の乗車になり意味を持たない。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["100", "210"], ["210", "100"]])

    result = upload(client, dataset, "preview", route_pk=route_pk, content=content).json()

    pairs = {(item["origin_id"], item["destination_id"]) for item in result["entries"]}
    assert (stops[0]["stop_id"], stops[0]["stop_id"]) not in pairs
    assert (stops[1]["stop_id"], stops[1]["stop_id"]) not in pairs


def test_unreadable_cells_are_reported_not_dropped(client: TestClient, dataset: Dataset) -> None:
    """**空欄として通さない。** 読めないマスは位置を名指しで返す。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["", "？？"], ["210", ""]])

    result = upload(client, dataset, "preview", route_pk=route_pk, content=content).json()

    assert any("？？" in warning for warning in result["warnings"])
    pairs = {(item["origin_id"], item["destination_id"]) for item in result["entries"]}
    assert (stops[0]["stop_id"], stops[1]["stop_id"]) not in pairs


def test_unmatched_headers_are_named(client: TestClient, dataset: Dataset) -> None:
    """**当たらなかった見出しを名指しで返す**(表記揺れは人が直す)。

    見出しが 1 つも当たらないと 422 になる(路線を間違えたと気付けるように)ので、
    実在する停留所の組を 1 つ入れつつ、架空の見出しも混ぜて確かめる。
    """
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"]), "存在しない停留所"]
    content = build_workbook(names, [["", "210", ""], ["210", "", ""], ["", "", ""]])

    result = upload(client, dataset, "preview", route_pk=route_pk, content=content).json()

    assert "存在しない停留所" in result["unmatched_headers"]


def test_stops_missing_from_the_table_are_reported(client: TestClient, dataset: Dataset) -> None:
    """**表に出てこない停留所を伝える。** そこは運賃が引けない。"""
    route_pk, stops = route_and_stops(client, dataset)
    if len(stops) < 3:
        pytest.skip("停留所が少ないフィードのため対象外")
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["", "210"], ["210", ""]])

    result = upload(client, dataset, "preview", route_pk=route_pk, content=content).json()

    assert result["stops_not_in_table"]
    assert any("運賃が引けません" in warning for warning in result["warnings"])


def test_garbage_file_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """Excel として読めないものは 422(黙って空の結果を返さない)。"""
    route_pk, _ = route_and_stops(client, dataset)

    response = upload(client, dataset, "preview", route_pk=route_pk, content=b"not an xlsx file")

    assert response.status_code == 422


def test_headers_matching_nothing_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**路線を間違えたときに気付ける。** 1 つも当たらなければ 422。"""
    route_pk, _ = route_and_stops(client, dataset)
    content = build_workbook(["架空A", "架空B"], [["", "210"], ["210", ""]])

    response = upload(client, dataset, "preview", route_pk=route_pk, content=content)

    assert response.status_code == 422


# =============================================================================
# 適用
# =============================================================================
def test_apply_uses_per_stop_zones_and_route_scoped_rules(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**停留所ごとのゾーン**(人はゾーンを管理しない)。規則は路線の規則として書く。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stop["stop_name"]) for stop in stops]
    rows = [
        [str(20 + i + j) if i != j else "" for j in range(len(names))] for i in range(len(names))
    ]
    content = build_workbook(names, rows)

    applied = upload(client, dataset, "apply", route_pk=route_pk, content=content)
    assert applied.status_code == 200, applied.text
    result = applied.json()

    assert result["pairs"] > 0
    assert result["assigned_stops"] == len(stops)

    db_session.expire_all()
    zones = dict(
        db_session.execute(
            text(
                "SELECT stop_id, zone_id FROM stops WHERE dataset_id = :ds AND zone_id IS NOT NULL"
            ),
            {"ds": dataset.id},
        ).all()
    )
    for stop_id, zone_id in zones.items():
        assert zone_id == stop_id

    rules = db_session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()
    assert rules
    assert {rule.route_pk for rule in rules} == {route_pk}


def test_apply_twice_does_not_pile_up(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """押し直せる操作にする(同じ表を 2 回当てても増えない)。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["", "210"], ["210", ""]])

    first = upload(client, dataset, "apply", route_pk=route_pk, content=content).json()
    second = upload(client, dataset, "apply", route_pk=route_pk, content=content).json()

    assert first["pairs"] == second["pairs"]
    db_session.expire_all()
    rules = db_session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()
    assert len(rules) == second["pairs"]


def test_export_then_apply_round_trips(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**Export した表をそのまま Import できる。** これが機能の値打ちの中心。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    first_pass = build_workbook(names, [["", "210"], ["210", ""]])
    upload(client, dataset, "apply", route_pk=route_pk, content=first_pass)

    exported = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": route_pk}
    ).content

    reapplied = upload(client, dataset, "apply", route_pk=route_pk, content=exported)
    assert reapplied.status_code == 200, reapplied.text

    db_session.expire_all()
    fares = db_session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    assert {item.fare_id for item in fares} >= {"JPY210"}


def test_readonly_dataset_is_rejected(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """読み取り専用の Dataset には当てない(要件16 の系)。"""
    route_pk, stops = route_and_stops(client, dataset)
    names = [str(stops[0]["stop_name"]), str(stops[1]["stop_name"])]
    content = build_workbook(names, [["", "210"], ["210", ""]])

    dataset.is_readonly = True
    db_session.commit()

    response = upload(client, dataset, "apply", route_pk=route_pk, content=content)

    assert response.status_code == 409


def test_viewer_cannot_import(db_client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """取り込みは editor 以上(読み取りも編集作業の一部)。"""
    login_as(db_client, db_session, username="viewer_excel", role="viewer")

    response = upload(db_client, dataset, "preview", route_pk=1, content=b"not an xlsx file")
    assert response.status_code == 403


def test_export_writes_formula_like_stop_name_as_string(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    route_pk, stops = route_and_stops(client, dataset)
    stop = db_session.scalars(
        select(Stop).where(Stop.dataset_id == dataset.id, Stop.stop_id == stops[0]["stop_id"])
    ).one()
    stop.stop_name = "=1+1"
    db_session.commit()

    response = client.get(
        f"/api/datasets/{dataset.id}/fares/excel/export", params={"route_pk": route_pk}
    )

    assert response.status_code == 200, response.text
    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    sheet = workbook.active
    cell = sheet.cell(row=1, column=2)
    assert cell.value == "=1+1"
    assert cell.data_type == "s"
