"""停留所(stops)の Excel 出し入れ。

**Export した表がそのまま Import できること**が値打ちの中心である
（`test_fare_excel.py` と同じ重点）。停留所が 1 件も無い Dataset では
サンプル行を出すこと、親駅(parent_station)がシート内の新規行を参照
できること（2 パス解決）を中心に確かめる。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.models.gtfs.core import Stop
from app.services import excel_reader, import_service, stops_excel_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="停留所(Excel)")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def empty_dataset(db_session: Session, project: Project) -> Dataset:
    """まだ何も取り込んでいない Dataset（stops 0 件）。"""
    item = Dataset(
        project_id=project.id, name="停留所 Excel（空）", source_type="upload", status="ready"
    )
    db_session.add(item)
    db_session.flush()
    db_session.commit()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project, tmp_path: Path) -> Dataset:
    item = Dataset(
        project_id=project.id, name="停留所 Excel 取り込み", source_type="upload", status="ready"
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
    login_as(db_client, db_session, username="editor_stops_excel", role="editor")
    return db_client


def read_sheet(content: bytes) -> tuple[list[Any], list[list[Any]]]:
    workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    headers = list(rows[0])
    return headers, [list(row) for row in rows[1:]]


def build_stops_workbook(rows: list[dict[str, Any]]) -> bytes:
    """`stops/excel/export` と同じ形(1 行目が列名)の .xlsx を作る。"""
    columns = stops_excel_service.COLUMNS
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for col, name in enumerate(columns, start=1):
        sheet.cell(row=1, column=col, value=name)
    for row_index, row in enumerate(rows, start=2):
        for col, name in enumerate(columns, start=1):
            sheet.cell(row=row_index, column=col, value=row.get(name))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def post_excel(client: TestClient, url: str, content: bytes) -> Any:
    return client.post(
        url,
        files={
            "file": (
                "stops.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )


# =============================================================================
# Export
# =============================================================================
def test_export_stops_excel_with_data(client: TestClient, dataset: Dataset) -> None:
    response = client.get(f"/api/datasets/{dataset.id}/stops/excel/export")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert 'filename="stops.xlsx"' in response.headers["content-disposition"]

    headers, rows = read_sheet(response.content)
    assert headers == list(stops_excel_service.COLUMNS)
    stop_ids = {row[headers.index("stop_id")] for row in rows}
    assert {"ST", "S1", "S2", "S3"} <= stop_ids

    s1 = next(row for row in rows if row[headers.index("stop_id")] == "S1")
    assert s1[headers.index("parent_station")] == "ST"


def test_export_stops_excel_when_empty_outputs_sample(
    client: TestClient, empty_dataset: Dataset
) -> None:
    response = client.get(f"/api/datasets/{empty_dataset.id}/stops/excel/export")

    assert response.status_code == 200, response.text
    assert 'filename="stops_sample.xlsx"' in response.headers["content-disposition"]

    headers, rows = read_sheet(response.content)
    stop_ids = [row[headers.index("stop_id")] for row in rows]
    assert stop_ids == ["1", "1_01", "1_02"]
    parent_of_branch = next(row for row in rows if row[headers.index("stop_id")] == "1_01")[
        headers.index("parent_station")
    ]
    assert parent_of_branch == "1"


# =============================================================================
# Preview（書き込まない）
# =============================================================================
def test_preview_new_rows_does_not_write(client: TestClient, dataset: Dataset) -> None:
    before = client.get(f"/api/datasets/{dataset.id}/stops", params={"page_size": 50}).json()[
        "total"
    ]

    content = build_stops_workbook(
        [
            {
                "stop_id": "NEW1",
                "stop_name": "新規停留所1",
                "stop_lat": 35.0,
                "stop_lon": 139.0,
                "location_type": 0,
            },
            {
                "stop_id": "NEW2",
                "stop_name": "新規停留所2",
                "stop_lat": 35.1,
                "stop_lon": 139.1,
                "location_type": 0,
            },
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 2
    assert body["updated"] == 0
    assert body["errors"] == []

    after = client.get(f"/api/datasets/{dataset.id}/stops", params={"page_size": 50}).json()[
        "total"
    ]
    assert after == before, "preview は書き込んではならない"


# =============================================================================
# Apply
# =============================================================================
def test_apply_creates_and_updates(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook(
        [
            {
                "stop_id": "NEW1",
                "stop_name": "新規停留所1",
                "stop_lat": 35.0,
                "stop_lon": 139.0,
                "location_type": 0,
            },
            {
                "stop_id": "S2",
                "stop_name": "市役所前（更新後）",
                "stop_lat": 35.685,
                "stop_lon": 139.77,
            },
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 1
    assert body["updated"] == 1
    assert body["errors"] == []

    items = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "NEW1"}
    ).json()["items"]
    assert items[0]["stop_name"] == "新規停留所1"

    items = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "S2"}
    ).json()["items"]
    assert items[0]["stop_name"] == "市役所前（更新後）"


def test_apply_resolves_parent_station_created_in_same_sheet(
    client: TestClient, dataset: Dataset
) -> None:
    """親駅・子停留所が両方とも新規でも、シート内で 2 パス解決できる。"""
    content = build_stops_workbook(
        [
            {
                "stop_id": "9",
                "stop_name": "新設駅",
                "stop_lat": 35.2,
                "stop_lon": 139.2,
                "location_type": 1,
            },
            {
                "stop_id": "9_01",
                "stop_name": "新設駅（のりば1）",
                "stop_lat": 35.201,
                "stop_lon": 139.201,
                "location_type": 0,
                "parent_station": "9",
            },
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 2
    assert body["errors"] == []

    child = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "9_01"}
    ).json()["items"][0]
    assert child["parent_station"]["stop_id"] == "9"


def test_apply_rejects_duplicate_stop_id_within_sheet(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook(
        [
            {"stop_id": "DUP", "stop_name": "重複1", "stop_lat": 35.0, "stop_lon": 139.0},
            {"stop_id": "DUP", "stop_name": "重複2", "stop_lat": 35.0, "stop_lon": 139.0},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 0
    assert len(body["errors"]) == 2
    assert all("重複" in error["message"] for error in body["errors"])


def test_apply_reports_unresolvable_parent(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook(
        [
            {
                "stop_id": "ORPHAN",
                "stop_name": "親のない子",
                "stop_lat": 35.0,
                "stop_lon": 139.0,
                "location_type": 0,
                "parent_station": "NO_SUCH_STOP",
            },
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    # 親駅の解決に失敗した行は、親なしの停留所として作成されない
    assert body["created"] == 0
    assert body["items"][0]["action"] == "error"
    assert len(body["errors"]) == 1
    assert "NO_SUCH_STOP" in body["errors"][0]["message"]


def test_preview_reports_unmatched_headers(client: TestClient, dataset: Dataset) -> None:
    columns = (*stops_excel_service.COLUMNS, "memo")
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for col, name in enumerate(columns, start=1):
        sheet.cell(row=1, column=col, value=name)
    sheet.cell(row=2, column=1, value="NEW1")
    sheet.cell(row=2, column=len(columns), value="スタッフ用メモ")
    buffer = io.BytesIO()
    workbook.save(buffer)

    response = post_excel(
        client, f"/api/datasets/{dataset.id}/stops/excel/preview", buffer.getvalue()
    )

    assert response.status_code == 200, response.text
    assert response.json()["unmatched_headers"] == ["memo"]


def test_apply_on_readonly_dataset_is_rejected(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    dataset.is_readonly = True
    db_session.commit()

    content = build_stops_workbook([{"stop_id": "NEW1", "stop_name": "新規停留所1"}])
    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "DATASET_READONLY"


def test_upload_too_large_is_rejected(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stops_excel_service, "MAX_UPLOAD_BYTES", 10)
    content = build_stops_workbook([{"stop_id": "NEW1", "stop_name": "新規停留所1"}])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# =============================================================================
# 新規作成の既定値（必須項目は停留所名だけ）
# =============================================================================
def test_apply_with_only_stop_name_fills_defaults(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook([{"stop_name": "名前だけの停留所"}])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 1
    assert body["errors"] == []

    item = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "名前だけの停留所"}
    ).json()["items"][0]
    assert item["stop_id"].isdigit()
    assert item["location_type"] == 0
    assert item["stop_lat"] == pytest.approx(35.681236)
    assert item["stop_lon"] == pytest.approx(139.767125)


def test_apply_missing_stop_name_is_rejected(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook([{"stop_code": "99"}])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 0
    assert len(body["errors"]) == 1
    assert "stop_name" in body["errors"][0]["message"]


def test_auto_stop_id_starts_after_existing_numeric_max(
    client: TestClient, dataset: Dataset, db_session: Session
) -> None:
    db_session.add(
        Stop(
            dataset_id=dataset.id,
            stop_id="5",
            stop_name="既存の連番停留所",
            stop_lat=35.0,
            stop_lon=139.0,
            location_type=0,
        )
    )
    db_session.commit()

    content = build_stops_workbook([{"stop_name": "次に採番される停留所"}])
    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    item = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "次に採番される停留所"}
    ).json()["items"][0]
    assert item["stop_id"] == "6"


def test_auto_stop_id_groups_consecutive_same_name_as_branches(
    client: TestClient, dataset: Dataset
) -> None:
    content = build_stops_workbook(
        [
            {"stop_name": "共通停留所"},
            {"stop_name": "共通停留所"},
            {"stop_name": "別の停留所"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 3

    common = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "共通停留所"}
    ).json()["items"]
    common_ids = sorted(item["stop_id"] for item in common)
    assert len(common_ids) == 2
    # **2 行以上のグループは裸の連番を使わず、両方とも枝番にする**
    base = common_ids[0].split("_")[0]
    assert common_ids == [f"{base}_001", f"{base}_002"]

    other = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "別の停留所"}
    ).json()["items"][0]
    # 名前が変わったら新しい連番になる（グループは連番を 1 つしか消費しない）
    assert other["stop_id"] == str(int(base) + 1)


def test_auto_stop_id_does_not_collide_with_explicit_id_in_same_sheet(
    client: TestClient, dataset: Dataset
) -> None:
    """同じシート内の明示的な stop_id と、自動採番の番号がぶつからない。

    既存の連番の最大値は DB だけを見て決めているため、シート内で明示的に
    「次の連番」を先取りする行があると、自動採番の行がそれに衝突して
    (更新扱いになって)黙って上書きしてしまわないかを確認する。
    """
    content = build_stops_workbook(
        [
            {"stop_id": "1", "stop_name": "明示的に指定した停留所"},
            {"stop_name": "自動採番される停留所"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["errors"] == []
    assert body["created"] == 2, "2 件とも新規のはずが、片方が他方の更新として扱われている"

    explicit = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "明示的に指定した停留所"}
    ).json()["items"]
    auto = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "自動採番される停留所"}
    ).json()["items"]
    assert len(explicit) == 1
    assert len(auto) == 1
    assert explicit[0]["stop_id"] != auto[0]["stop_id"]


def test_auto_stop_id_realistic_mixed_sheet(client: TestClient, dataset: Dataset) -> None:
    """単独の駅と、2 行連続する駅が混ざったシート（実際の報告例）。"""
    content = build_stops_workbook(
        [
            {"stop_name": "富山駅"},
            {"stop_name": "高岡駅"},
            {"stop_name": "高岡駅"},
            {"stop_name": "氷見駅"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    assert response.json()["created"] == 4

    def stop_id_of(name: str) -> list[str]:
        items = client.get(
            f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": name}
        ).json()["items"]
        return sorted(item["stop_id"] for item in items)

    toyama = stop_id_of("富山駅")
    takaoka = stop_id_of("高岡駅")
    himi = stop_id_of("氷見駅")

    assert len(toyama) == 1
    assert "_" not in toyama[0]  # 単独行は裸の連番（枝番なし）
    base = takaoka[0].split("_")[0]
    assert takaoka == [f"{base}_001", f"{base}_002"]
    assert "_" not in himi[0]
    assert int(himi[0]) == int(base) + 1


def test_auto_stop_id_group_of_three(client: TestClient, dataset: Dataset) -> None:
    content = build_stops_workbook(
        [
            {"stop_name": "3連続駅"},
            {"stop_name": "3連続駅"},
            {"stop_name": "3連続駅"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    assert response.json()["created"] == 3

    items = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "3連続駅"}
    ).json()["items"]
    ids = sorted(item["stop_id"] for item in items)
    base = ids[0].split("_")[0]
    assert ids == [f"{base}_001", f"{base}_002", f"{base}_003"]


def test_auto_stop_id_group_broken_by_error_row(client: TestClient, dataset: Dataset) -> None:
    """同じ名前でも、間にエラー行(重複する明示的 stop_id)を挟むと別グループになる。"""
    content = build_stops_workbook(
        [
            {"stop_name": "分断される駅"},
            {"stop_id": "DUP", "stop_name": "重複A"},
            {"stop_id": "DUP", "stop_name": "重複B"},
            {"stop_name": "分断される駅"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 2
    assert len(body["errors"]) == 2  # DUP の 2 行

    items = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "分断される駅"}
    ).json()["items"]
    ids = sorted(item["stop_id"] for item in items)
    assert len(ids) == 2
    # 間の行がエラーで分断されたので、どちらも裸の連番（枝番にならない）
    assert "_" not in ids[0]
    assert "_" not in ids[1]
    assert ids[0] != ids[1]


def test_auto_stop_id_group_broken_by_explicit_id_row(client: TestClient, dataset: Dataset) -> None:
    """同じ名前でも、間に明示的な stop_id の行を挟むと別グループになる。"""
    content = build_stops_workbook(
        [
            {"stop_name": "分断される駅2"},
            {"stop_id": "BETWEEN", "stop_name": "分断される駅2"},
            {"stop_name": "分断される駅2"},
        ]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 3
    assert body["errors"] == []

    items = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "分断される駅2"}
    ).json()["items"]
    auto_ids = sorted(item["stop_id"] for item in items if item["stop_id"] != "BETWEEN")
    assert len(auto_ids) == 2
    # 間の行が明示的 stop_id を持つので、両端は別グループ（裸の連番）
    assert "_" not in auto_ids[0]
    assert "_" not in auto_ids[1]
    assert auto_ids[0] != auto_ids[1]


def test_auto_stop_id_bootstraps_from_one_on_empty_dataset(
    client: TestClient, empty_dataset: Dataset
) -> None:
    content = build_stops_workbook([{"stop_name": "最初の停留所"}])

    response = post_excel(client, f"/api/datasets/{empty_dataset.id}/stops/excel/apply", content)

    assert response.status_code == 200, response.text
    assert response.json()["created"] == 1

    item = client.get(f"/api/datasets/{empty_dataset.id}/stops", params={"page_size": 50}).json()[
        "items"
    ][0]
    assert item["stop_id"] == "1"


# =============================================================================
# 境界値（MAX_ROWS / MAX_UPLOAD_BYTES）
# =============================================================================
def test_apply_accepts_exactly_max_rows(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stops_excel_service, "MAX_ROWS", 5)
    content = build_stops_workbook([{"stop_name": f"上限ぴったり{i}"} for i in range(5)])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rows"] == 5
    assert body["created"] == 5
    assert body["errors"] == []


def test_apply_rejects_more_than_max_rows(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stops_excel_service, "MAX_ROWS", 5)
    content = build_stops_workbook([{"stop_name": f"上限超え{i}"} for i in range(6)])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# =============================================================================
# 画面の表形式入力（JSON）
# =============================================================================
def post_table(client: TestClient, url: str, rows: list[dict[str, Any]]) -> Any:
    return client.post(url, json={"rows": rows})


def test_table_preview_returns_auto_values_without_writing(
    client: TestClient, empty_dataset: Dataset
) -> None:
    before = client.get(f"/api/datasets/{empty_dataset.id}/stops").json()["total"]
    response = post_table(
        client,
        f"/api/datasets/{empty_dataset.id}/stops/table/preview",
        [{"stop_name": "表入力の停留所", "stop_lat": 36.7, "stop_lon": 137.2}],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 1
    assert body["updated"] == 0
    assert body["errors"] == []
    item = body["items"][0]
    assert item["action"] == "create"
    assert item["stop_id"] == "1"
    assert item["values"]["stop_id"] == "1"
    assert item["values"]["stop_name"] == "表入力の停留所"
    assert item["values"]["location_type"] == 0
    assert item["values"]["stop_lat"] == pytest.approx(36.7)
    assert item["values"]["stop_lon"] == pytest.approx(137.2)

    after = client.get(f"/api/datasets/{empty_dataset.id}/stops").json()["total"]
    assert after == before, "preview は書き込んではならない"


def test_table_preview_does_not_invent_tokyo_coordinates(
    client: TestClient, empty_dataset: Dataset
) -> None:
    """画面の新規行に座標を入力しなければ、東京駅の座標を勝手に補わない。"""
    response = post_table(
        client,
        f"/api/datasets/{empty_dataset.id}/stops/table/preview",
        [{"stop_name": "座標のない停留所"}],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 0
    item = body["items"][0]
    assert item["action"] == "error"
    assert item["errors"]
    assert item["values"].get("stop_lat") is None
    assert item["values"].get("stop_lon") is None


def test_table_apply_creates_groups_and_rejects_existing_stop_id_on_new_row(
    client: TestClient, dataset: Dataset
) -> None:
    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [
            {"stop_name": "表入力の共通停留所", "stop_lat": 36.7, "stop_lon": 137.2},
            {"stop_name": "表入力の共通停留所", "stop_lat": 36.7, "stop_lon": 137.2},
            {"stop_id": "S2", "stop_name": "市役所前（表形式で上書き）"},
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 2
    assert body["updated"] == 0
    assert len(body["errors"]) == 1
    assert [item["action"] for item in body["items"]] == ["create", "create", "error"]
    assert "既に使われています" in body["items"][2]["errors"][0]

    common = client.get(
        f"/api/datasets/{dataset.id}/stops",
        params={"page_size": 50, "q": "表入力の共通停留所"},
    ).json()["items"]
    ids = sorted(item["stop_id"] for item in common)
    assert len(ids) == 2
    assert ids[0].endswith("_001")
    assert ids[1].endswith("_002")

    existing = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "S2"}
    ).json()["items"][0]
    assert existing["stop_name"] != "市役所前（表形式で上書き）"


def test_table_edit_updates_existing_row_and_rejects_stale_version(
    client: TestClient, dataset: Dataset
) -> None:
    path = f"/api/datasets/{dataset.id}/stops"
    original = client.get(path, params={"stop_id": "S1"}).json()["items"][0]
    row_path = f"{path}/{original['pk']}"
    patch = {
        "_pk": original["pk"],
        "_version": original["version"],
        "stop_id": original["stop_id"],
        "stop_name": "駅前（編集）",
        "parent_station": None,
        "zone_id": None,
    }
    preview = post_table(client, f"{path}/table/preview", [patch]).json()
    assert preview["updated"] == 1
    assert client.get(row_path).json()["stop_name"] == original["stop_name"]

    saved = post_table(client, f"{path}/table/apply", [patch]).json()
    assert saved["updated"] == 1
    current = client.get(row_path).json()
    assert saved["items"][0]["pk"] == original["pk"]
    assert saved["items"][0]["version"] == current["version"] > original["version"]
    assert current["parent_station"] is None
    assert current["zone_id"] is None
    assert current["stop_lat"] == original["stop_lat"]

    stale = post_table(
        client, f"{path}/table/apply", [{**patch, "stop_name": "古い版からの上書き"}]
    ).json()
    assert stale["updated"] == 0
    assert stale["items"][0]["errors"]
    assert client.get(row_path).json()["stop_name"] == "駅前（編集）"


def test_table_apply_inherits_parent_location_when_coordinates_omitted(
    client: TestClient, dataset: Dataset
) -> None:
    post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [
            {
                "stop_id": "PARENT1",
                "stop_name": "親停留所",
                "stop_lat": 35.5,
                "stop_lon": 139.5,
                "location_type": 1,
            }
        ],
    )

    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [
            {
                "stop_id": "PARENT1_01",
                "stop_name": "親停留所（のりば1）",
                "location_type": 0,
                "parent_station": "PARENT1",
            }
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 1
    assert body["errors"] == []
    child = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"page_size": 50, "q": "PARENT1_01"}
    ).json()["items"][0]
    assert child["stop_lat"] == pytest.approx(35.5)
    assert child["stop_lon"] == pytest.approx(139.5)


def test_table_apply_reports_row_errors_and_keeps_valid_rows(
    client: TestClient, dataset: Dataset
) -> None:
    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [
            {"stop_name": "正常な停留所", "stop_lat": 36.7, "stop_lon": 137.2},
            {"stop_code": "99"},
            {"stop_id": "DUP", "stop_name": "重複1", "stop_lat": 36.7, "stop_lon": 137.2},
            {"stop_id": "DUP", "stop_name": "重複2", "stop_lat": 36.7, "stop_lon": 137.2},
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 1
    assert len(body["errors"]) == 3
    assert body["items"][0]["action"] == "create"
    assert "stop_name" in body["errors"][0]["message"]
    assert "重複" in body["errors"][1]["message"]
    assert "重複" in body["errors"][2]["message"]


def test_table_preview_rejects_empty_rows(client: TestClient, dataset: Dataset) -> None:
    response = post_table(client, f"/api/datasets/{dataset.id}/stops/table/preview", [])

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# =============================================================================
# stop_access / Excel の安全対策
# =============================================================================
def test_stop_access_roundtrips_through_table_and_excel(
    client: TestClient, dataset: Dataset
) -> None:
    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [{"stop_name": "アクセス停留所", "stop_access": 1, "stop_lat": 36.7, "stop_lon": 137.2}],
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["values"]["stop_access"] == 1
    stop_pk = item["pk"]
    stop_id = item["stop_id"]
    version = item["version"]

    response = client.get(f"/api/datasets/{dataset.id}/stops/excel/export")
    assert response.status_code == 200
    headers, rows = read_sheet(response.content)
    assert headers[-1] == "stop_access"
    row = next(row for row in rows if row[headers.index("stop_id")] == stop_id)
    assert row[headers.index("stop_access")] == 1

    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [{"_pk": stop_pk, "_version": version, "stop_id": stop_id, "stop_access": None}],
    )
    assert response.status_code == 200, response.text
    cleared = response.json()["items"][0]
    assert cleared["values"]["stop_access"] is None
    version = cleared["version"]

    content = build_stops_workbook([{"stop_id": stop_id, "stop_name": "アクセス停留所"}])
    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)
    assert response.status_code == 200, response.text
    assert response.json()["errors"] == []
    after_blank = client.get(
        f"/api/datasets/{dataset.id}/stops", params={"stop_id": stop_id}
    ).json()["items"][0]
    assert after_blank["stop_access"] is None

    content = build_stops_workbook(
        [{"stop_id": stop_id, "stop_name": "アクセス停留所", "stop_access": 1}]
    )
    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", content)
    assert response.status_code == 200, response.text
    assert response.json()["errors"] == []
    after_set = client.get(f"/api/datasets/{dataset.id}/stops", params={"stop_id": stop_id}).json()[
        "items"
    ][0]
    assert after_set["stop_access"] == 1
    assert after_set["version"] > version


def test_excel_export_writes_formula_like_text_as_string_and_roundtrips(
    client: TestClient, dataset: Dataset
) -> None:
    response = post_table(
        client,
        f"/api/datasets/{dataset.id}/stops/table/apply",
        [{"stop_name": "=1+1", "stop_lat": 36.7, "stop_lon": 137.2}],
    )
    assert response.status_code == 200, response.text
    stop_id = response.json()["items"][0]["stop_id"]

    exported = client.get(f"/api/datasets/{dataset.id}/stops/excel/export")
    assert exported.status_code == 200
    workbook = openpyxl.load_workbook(io.BytesIO(exported.content))
    sheet = workbook.active
    headers = [cell.value for cell in sheet[1]]
    row_index = next(
        row
        for row in range(2, sheet.max_row + 1)
        if sheet.cell(row=row, column=headers.index("stop_id") + 1).value == stop_id
    )
    cell = sheet.cell(row=row_index, column=headers.index("stop_name") + 1)
    assert cell.value == "=1+1"
    assert cell.data_type == "s"

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/apply", exported.content)
    assert response.status_code == 200, response.text
    items = client.get(f"/api/datasets/{dataset.id}/stops", params={"stop_id": stop_id}).json()[
        "items"
    ]
    assert items[0]["stop_name"] == "=1+1"


def test_excel_rejects_uncompressed_size_over_limit(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(excel_reader, "MAX_UNCOMPRESSED_BYTES", 100)
    content = build_stops_workbook([{"stop_name": "大きすぎる"}] * 2)

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_excel_rejects_too_many_scanned_rows(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(excel_reader, "MAX_SCAN_ROWS", 3)
    content = build_stops_workbook(
        [{"stop_name": "1行目"}, {"stop_name": "2行目"}, {"stop_name": "3行目"}]
    )

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 422, response.text


def test_excel_rejects_too_many_columns(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(excel_reader, "MAX_COLUMNS", 3)
    content = build_stops_workbook([{"stop_name": "列超過"}])

    response = post_excel(client, f"/api/datasets/{dataset.id}/stops/excel/preview", content)

    assert response.status_code == 422, response.text


def test_excel_reports_actual_row_number_with_blank_rows(
    client: TestClient, dataset: Dataset
) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    headers = list(stops_excel_service.COLUMNS)
    for col, name in enumerate(headers, start=1):
        sheet.cell(row=1, column=col, value=name)
    sheet.cell(row=2, column=1, value="VALID1")
    sheet.cell(row=2, column=headers.index("stop_name") + 1, value="有効行")
    # 3 行目は空行
    sheet.cell(row=4, column=1, value="INVALID4")
    sheet.cell(row=4, column=headers.index("stop_name") + 1, value="不正行")
    sheet.cell(row=4, column=headers.index("stop_lat") + 1, value="bad")
    buffer = io.BytesIO()
    workbook.save(buffer)

    response = post_excel(
        client, f"/api/datasets/{dataset.id}/stops/excel/preview", buffer.getvalue()
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [error["row"] for error in body["errors"]] == [4]


def test_read_excel_rows_allows_3000_rows_with_all_columns() -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    headers = list(stops_excel_service.COLUMNS)
    for col, name in enumerate(headers, start=1):
        sheet.cell(row=1, column=col, value=name)
    for row in range(2, 3002):
        for col in range(1, len(headers) + 1):
            sheet.cell(row=row, column=col, value=f"v{row}" if col > 1 else f"S{row}")
    buffer = io.BytesIO()
    workbook.save(buffer)

    rows = excel_reader.read_excel_rows(buffer.getvalue(), max_data_rows=3000)

    assert len(rows) == 3001
    assert rows[-1][0] == 3001
