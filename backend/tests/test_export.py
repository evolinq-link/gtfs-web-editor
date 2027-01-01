"""GTFS の書き出しと Round Trip（要件28 / 設計書 G-3・G-4）。

**取り込んだものを失わずに書き戻せること**が要件28 の中身である。ここでは
G-4 の判定方法をそのまま実装して比べる。

    normalize(feed) = ファイル集合（空ファイルは無視）
                      各ファイル: 行を値の集合としてソートした列挙

許容する差（G-4 の表）: 行順・列順・時刻の桁揃え・数値の表記・
空文字と列の欠落・BOM と改行。**それ以外の差は失敗**として扱う。
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ConflictError
from app.gtfs.gtfs_time import format_time, parse_time
from app.gtfs.issues import IssueCollector
from app.gtfs.issues import Severity as IssueSeverity
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.spec import get_spec
from app.gtfs.spec.types import Requirement
from app.gtfs.validation.context import ValidationContext
from app.gtfs.validation.runner import run_validation
from app.gtfs.writer import export_to_zip
from app.integrations.archive import SafeZipArchive
from app.integrations.storage import FileStore
from app.models import Dataset, Project, User
from app.models.dataset import DatasetFile
from app.models.export import Export
from app.services import export_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project, make_user
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


TIME_PATTERN = re.compile(r"^\d{1,3}:\d{1,2}(:\d{1,2})?$")


def _value(raw: str) -> str:
    """G-4 の値の正規化。**数値と時刻の表記の違いを吸収する**。

    ID を数値扱いしないよう、`0` 始まりや区切りを含む値は文字列のまま比べる
    （`01` と `1`、`10_01` は別物である）。
    """
    text = raw.strip()
    if not text:
        return ""
    # **時刻の桁揃えを吸収する**（`7:05` と `07:05:00` は同じ時刻 / G-4）
    if TIME_PATTERN.match(text):
        return format_time(parse_time(text))
    looks_numeric = "." in text or (
        text.lstrip("-").isdigit() and not text.lstrip("-").startswith("0")
    )
    if looks_numeric:
        try:
            return f"{float(text):.9g}"
        except ValueError:
            return text
    return text


def normalize(path: Path) -> dict[str, list[tuple[tuple[str, str], ...]]]:
    """G-4 の `normalize`。行順・列順・空文字と欠落・数値の表記を吸収する。"""
    result: dict[str, list[tuple[tuple[str, str], ...]]] = {}
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.endswith(".txt"):
                continue
            content = archive.read(name).decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(content)))
            if not rows:
                continue  # 空ファイルは無視する（G-4）
            result[name] = sorted(
                tuple(sorted((key, _value(value or "")) for key, value in row.items() if value))
                for row in rows
            )
    return result


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="出力")
    db_session.add(item)
    db_session.flush()
    return item


def import_feed(db_session: Session, project: Project, fixture: str, tmp_path: Path) -> Dataset:
    dataset = Dataset(project_id=project.id, name=fixture, source_type="upload", status="ready")
    db_session.add(dataset)
    db_session.flush()

    zip_path = build_zip(fixture, tmp_path / f"{fixture}.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)
    dataset.original_file_path = None  # 原本 ZIP は保存していない
    db_session.commit()
    return dataset


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_export", role="editor")
    return db_client


# =============================================================================
# Round Trip（要件28）
# =============================================================================
@pytest.mark.parametrize("fixture", ["mini_feed_jp4", "mini_feed_jp3", "mini_feed_jp2"])
def test_round_trip_keeps_every_row(
    db_session: Session, project: Project, tmp_path: Path, fixture: str
) -> None:
    """**取り込み → 出力で内容が変わらないこと。**

    `as_imported` で判定する。既定の `gtfs_jp_4` は旧版 JP ファイルを意図的に
    落とすため、第3版データの Round Trip は原理的に一致しない（G-4）。
    """
    dataset = import_feed(db_session, project, fixture, tmp_path)
    original = build_zip(fixture, tmp_path / "original.zip")

    exported = tmp_path / "exported.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")

    before, after = normalize(original), normalize(exported)

    assert set(after) == set(before), f"ファイル集合が違う: {set(before) ^ set(after)}"
    for name in sorted(before):
        assert after[name] == before[name], f"{name} の内容が変わった"


def test_round_trip_survives_editing(db_session: Session, project: Project, tmp_path: Path) -> None:
    """**編集した値が出力に出ること。** それが Export の目的である。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    db_session.execute(
        text(
            "UPDATE stops SET stop_name = '改名した停留所' "
            "WHERE dataset_id = :ds AND stop_id = 'S1'"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    exported = tmp_path / "edited.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")

    with zipfile.ZipFile(exported) as archive:
        content = archive.read("stops.txt").decode("utf-8")
    assert "改名した停留所" in content


def test_times_over_24_hours_are_kept(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**24 時間超の時刻を壊さない**（要件11）。`25:30:00` が丸まらないこと。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    exported = tmp_path / "times.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")

    with zipfile.ZipFile(exported) as archive:
        content = archive.read("stop_times.txt").decode("utf-8")
    assert "25:" in content, "24 時間超の時刻が見つからない（フィクスチャの前提が崩れた）"


def test_unknown_columns_come_back(db_session: Session, project: Project, tmp_path: Path) -> None:
    """**仕様に無い列を落とさない**（要件6）。取り込んだ列がそのまま出ること。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    original = build_zip("mini_feed_jp4", tmp_path / "orig.zip")

    with zipfile.ZipFile(original) as archive:
        source_header = archive.read("stops.txt").decode("utf-8-sig").splitlines()[0]

    exported = tmp_path / "unknown.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")
    with zipfile.ZipFile(exported) as archive:
        exported_header = archive.read("stops.txt").decode("utf-8-sig").splitlines()[0]

    # 列順まで原本どおり（`dataset_files.header_columns` から復元する）
    assert exported_header == source_header


def test_schedule_license_file_roundtrip(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    dataset = Dataset(project_id=project.id, name="Licenses", source_type="upload")
    db_session.add(dataset)
    db_session.flush()
    source = tmp_path / "licenses-source.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(
            "licenses.txt",
            "licensed_table_name,license_spdx_id,custom_license_url\n"
            ",CC-BY-4.0,\n"
            "shapes,,https://example.com/license\n",
        )
    collector = IssueCollector()
    with SafeZipArchive(source) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=collector,
            profile="international",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)
    assert result.row_counts["licenses"] == 2
    assert "licenses.txt" not in result.unknown_files

    destination = tmp_path / "licenses-output.zip"
    output = export_to_zip(
        db_session, dataset, destination, target_spec="international", profile="international"
    )
    assert output.file_counts["licenses.txt"] == 2
    assert normalize(destination)["licenses.txt"] == normalize(source)["licenses.txt"]


def test_legacy_files_depend_on_target_spec(
    db_session: Session, project: Project, tmp_path: Path
) -> None:
    """第4.0版では旧版拡張を出さない。第3版では出す（設計書 G-3 の表）。"""
    dataset = import_feed(db_session, project, "mini_feed_jp3", tmp_path)

    jp4 = tmp_path / "jp4.zip"
    jp3 = tmp_path / "jp3.zip"
    export_to_zip(db_session, dataset, jp4, target_spec="gtfs_jp_4", profile="gtfs_jp_4")
    export_to_zip(db_session, dataset, jp3, target_spec="gtfs_jp_3", profile="gtfs_jp_3")

    with zipfile.ZipFile(jp4) as archive:
        assert "agency_jp.txt" not in archive.namelist()
        assert "office_jp.txt" not in archive.namelist()
        # 参照先の office_jp.txt を書かないので、それを指す列も書かない（第4.0版 参考1）
        trips_header = archive.read("trips.txt").decode("utf-8").splitlines()[0].split(",")
        assert "jp_office_id" not in trips_header
        assert "jp_pattern_id" in trips_header  # 第4.0版の本文に残る拡張列は書く
    international = tmp_path / "international.zip"
    export_to_zip(
        db_session, dataset, international, target_spec="international", profile="gtfs_jp_4"
    )
    with zipfile.ZipFile(international) as archive:
        assert "agency_jp.txt" not in archive.namelist()
        assert "office_jp.txt" not in archive.namelist()
        header = archive.read("trips.txt").decode("utf-8").splitlines()[0].split(",")
        assert not any(field.startswith("jp_") for field in header)
        assert "trip_id" in header

    with zipfile.ZipFile(jp3) as archive:
        assert "agency_jp.txt" in archive.namelist()
        assert "jp_office_id" in archive.read("trips.txt").decode("utf-8").splitlines()[0]
        # **データは DB に残っている**ので、版を変えれば再度出力できる（G-3）
        assert archive.read("agency_jp.txt").decode("utf-8").count("\r\n") >= 2


def _read_csv(archive: zipfile.ZipFile, name: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig")))
    rows = list(reader)
    return list(reader.fieldnames or []), rows


@pytest.mark.parametrize("raw", ["0", "1", "2", ""])
def test_cemv_support_round_trip(
    db_session: Session, project: Project, tmp_path: Path, raw: str
) -> None:
    original = build_zip("mini_feed_jp4", tmp_path / "original.zip")
    source = tmp_path / "with-cemv.zip"
    filenames = {"agency.txt", "routes.txt"}
    with zipfile.ZipFile(original) as before, zipfile.ZipFile(source, "w") as archive:
        for name in before.namelist():
            if name not in filenames:
                archive.writestr(name, before.read(name))
                continue
            columns, rows = _read_csv(before, name)
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=[*columns, "cemv_support"])
            writer.writeheader()
            writer.writerows({**row, "cemv_support": raw} for row in rows)
            archive.writestr(name, output.getvalue())

    dataset = Dataset(project_id=project.id, name="cEMV", source_type="upload", status="ready")
    db_session.add(dataset)
    db_session.flush()
    collector = IssueCollector()
    with SafeZipArchive(source) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=collector,
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)
    assert not any(issue.column_name == "cemv_support" for issue in collector.issues)

    exported = tmp_path / "exported.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")
    with zipfile.ZipFile(exported) as archive:
        for name in filenames:
            _, rows = _read_csv(archive, name)
            assert rows and {row["cemv_support"] for row in rows} == {raw}


@pytest.mark.parametrize("fixture", ["mini_feed_jp4", "mini_feed_jp3", "mini_feed_jp2"])
def test_jp4_export_meets_required_files_and_fields(
    db_session: Session, project: Project, tmp_path: Path, fixture: str
) -> None:
    """**第4.0版で出力した ZIP そのものを開いて確かめる**（受入条件 AC-16 / A-5）。

    1. 第4.0版の必須ファイルがすべてある
    2. 書いたファイルの必須フィールドが列見出しにあり、全行に値がある
    3. 旧版だけの拡張（ファイル・列）を書かない
    4. 出力した ZIP を取り込み直して第4.0版で検証すると ERROR が 0 件
       （条件付き必須など、前提によって決まる規則はここで確かめる）

    旧版（第3版・第2版）のデータを第4.0版へ変換して出力する場合も同じ条件を満たす。
    """
    dataset = import_feed(db_session, project, fixture, tmp_path)
    exported = tmp_path / "jp4.zip"
    export_to_zip(db_session, dataset, exported, target_spec="gtfs_jp_4", profile="gtfs_jp_4")

    spec = get_spec("gtfs_jp_4")
    with zipfile.ZipFile(exported) as archive:
        names = set(archive.namelist())
        missing_files = {f.filename for f in spec.required_files()} - names
        assert not missing_files, f"必須ファイルが無い: {missing_files}"

        for file_spec in spec.files:
            if file_spec.filename not in names:
                continue
            assert not file_spec.legacy_jp, f"旧版だけのファイルを書いた: {file_spec.filename}"
            header, rows = _read_csv(archive, file_spec.filename)
            assert not [f.name for f in file_spec.fields if f.legacy_jp and f.name in header], (
                f"{file_spec.filename} に旧版だけの列を書いた"
            )
            for field in file_spec.fields:
                if field.requirement is not Requirement.REQUIRED or field.legacy_jp:
                    continue
                assert field.name in header, f"{file_spec.filename} に必須列 {field.name} が無い"
                empty = [index for index, row in enumerate(rows, 2) if not row[field.name]]
                assert not empty, f"{file_spec.filename}.{field.name} が空の行: {empty}"

    reimported = Dataset(project_id=project.id, name=f"{fixture}-reimport", source_type="upload")
    db_session.add(reimported)
    db_session.flush()
    with SafeZipArchive(exported) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=reimported.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, reimported, result)
    assert result.version.version == "jp_4"

    collector = IssueCollector()
    run_validation(
        ValidationContext(
            session=db_session,
            dataset_id=reimported.id,
            spec=spec,
            collector=collector,
            present_files=frozenset({*result.file_metas, *result.unknown_files}),
            file_metas=result.file_metas,
            row_counts=result.row_counts,
            gtfs_jp_version=result.version.version,
        )
    )
    errors = [
        f"{issue.code}: {issue.message}"
        for issue in collector.issues
        if issue.severity is IssueSeverity.ERROR
    ]
    assert errors == []


def test_edited_jp_trip_fields_are_viewable_and_exported(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """jp_pattern_id / jp_trip_desc / jp_trip_desc_symbol を閲覧・編集でき、
    第4.0版の出力に編集後の値が出る（受入条件 A-4）。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    base = f"/api/datasets/{dataset.id}/trips"

    listed = client.get(base, params={"trip_id": "T1"})
    assert listed.status_code == 200, listed.text
    trip = listed.json()["items"][0]
    for column in ("jp_pattern_id", "jp_trip_desc", "jp_trip_desc_symbol"):
        assert column in trip, f"一覧で {column} が見えない"

    edited = {
        "jp_pattern_id": "P-EDITED",
        "jp_trip_desc": "急行・市役所経由",
        "jp_trip_desc_symbol": "急",
    }
    response = client.patch(f"{base}/{trip['pk']}", json={"version": trip["version"], **edited})
    assert response.status_code == 200, response.text

    reread = client.get(f"{base}/{trip['pk']}").json()
    assert {key: reread[key] for key in edited} == edited

    exported = tmp_path / "edited.zip"
    export_to_zip(db_session, dataset, exported, target_spec="gtfs_jp_4", profile="gtfs_jp_4")
    with zipfile.ZipFile(exported) as archive:
        _, rows = _read_csv(archive, "trips.txt")
    row = next(item for item in rows if item["trip_id"] == "T1")
    assert {key: row[key] for key in edited} == edited


# =============================================================================
# API（API 設計 5-3）
# =============================================================================
def run_export(
    client: TestClient, db_session: Session, dataset: Dataset, **payload: object
) -> dict[str, object]:
    """出力を実行して成果物を返す。

    **API は 202 + Job である**（設計書 G-3）。Job の本体は worker が
    **別のセッション**で走るため、テストの transaction からは見えない。そこで
    ここでは 2 つを分けて確かめる。

      1. POST が 202 で `EXPORT` の Job を積むこと（API の契約）
      2. その Job が呼ぶ Service を同じセッションで実行した結果（成果物）

    タスク本体（`app.jobs.tasks.export_gtfs_zip`）は Job から Service を呼ぶ
    だけの薄い層なので、ここでは Service を直接呼ぶ。
    """
    accepted = client.post(f"/api/datasets/{dataset.id}/exports", json=payload)
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["type"] == "EXPORT"

    actor = db_session.scalars(select(User).where(User.username == "editor_export")).one()
    export = export_service.create_export(
        db_session,
        dataset,
        target_spec=payload.get("target_spec"),  # type: ignore[arg-type]
        skip_validation=bool(payload.get("skip_validation")),
        actor=actor,
    )
    db_session.flush()
    return dict(client.get(f"/api/datasets/{dataset.id}/exports/{export.id}").json())


def test_export_and_download(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    body = run_export(client, db_session, dataset)
    assert body["status"] == "ready"
    assert body["sha256"]
    assert body["file_counts"]["stops.txt"] > 0
    assert body["error_count"] == 0
    assert body["compliance_status"] == "compliant"
    assert body["compliant"] is True

    download = client.get(f"/api/datasets/{dataset.id}/exports/{body['id']}/download")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    assert download.headers["x-checksum-sha256"] == body["sha256"]
    assert zipfile.ZipFile(io.BytesIO(download.content)).namelist()

    listed = client.get(f"/api/datasets/{dataset.id}/exports").json()
    assert [item["id"] for item in listed] == [body["id"]]


def test_export_detail_is_reachable(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**詳細取得の経路があること。**

    無いと `/{ds}/{resource}/{pk}` に落ちて「テーブルが見つかりません: exports」
    という無関係な 404 になる（実際にそうなっていた）。
    """
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    export_id = run_export(client, db_session, dataset)["id"]

    detail = client.get(f"/api/datasets/{dataset.id}/exports/{export_id}")

    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == export_id
    assert detail.json()["file_counts"]["stops.txt"] > 0
    # 存在しない Export は Export として 404（テーブルの話にしない）
    missing = client.get(f"/api/datasets/{dataset.id}/exports/999999")
    assert missing.status_code == 404
    assert "Export" in missing.json()["error"]["message"]


def test_export_download_rejects_path_outside_file_store(
    client: TestClient, db_session: Session, project: Project
) -> None:
    store = FileStore()
    secret = store.root.parent / "export-traversal-secret.txt"
    secret.write_text("secret", encoding="utf-8")
    try:
        dataset = Dataset(
            project_id=project.id, name="パス検査", source_type="upload", status="ready"
        )
        db_session.add(dataset)
        db_session.flush()
        export = Export(
            dataset_id=dataset.id,
            target_spec="gtfs_jp_4",
            status="ready",
            filename="evil.zip",
            file_path="../export-traversal-secret.txt",
            file_counts={},
            passthrough_files=[],
        )
        db_session.add(export)
        db_session.commit()

        response = client.get(f"/api/datasets/{dataset.id}/exports/{export.id}/download")

        assert response.status_code == 404
        assert response.content != b"secret"
    finally:
        secret.unlink(missing_ok=True)


def test_deleted_artifact_is_404_but_history_remains(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**履歴は残し、成果物だけ消す。** 何を出したかの記録に価値がある。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    export_id = run_export(client, db_session, dataset)["id"]

    removed = client.delete(f"/api/datasets/{dataset.id}/exports/{export_id}")
    assert removed.status_code == 200
    assert removed.json()["status"] == "deleted"

    assert client.get(f"/api/datasets/{dataset.id}/exports/{export_id}/download").status_code == 404
    assert len(client.get(f"/api/datasets/{dataset.id}/exports").json()) == 1


def test_invalid_target_spec_is_422(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    response = client.post(f"/api/datasets/{dataset.id}/exports", json={"target_spec": "gtfs_jp_9"})

    assert response.status_code == 422


def test_export_with_validation_errors_is_not_compliant(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """ERROR が残る出力は準拠扱いにしない。"""
    dataset = import_feed(db_session, project, "mini_feed_broken", tmp_path)

    body = run_export(client, db_session, dataset)

    assert body["error_count"] > 0
    assert body["compliance_status"] == "errors"
    assert body["compliant"] is False


def test_export_without_validation_is_unverified(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """検証を省いた出力は「未検証」であり準拠とは言わない。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    body = run_export(client, db_session, dataset, skip_validation=True)

    assert body["validation_run_id"] is None
    assert body["compliance_status"] == "unverified"
    assert body["compliant"] is False


def test_export_with_passthrough_files_is_unverified(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """Tier D ファイルを原本から同梱した出力は検証対象外として未検証にする。"""
    from app.api.schemas.dataset import ExportRead

    body = ExportRead(
        id=1,
        dataset_id=1,
        target_spec="gtfs_jp_4",
        status="ready",
        filename="passthrough.zip",
        byte_size=None,
        sha256=None,
        file_counts={},
        passthrough_files=["locations.geojson"],
        validation_run_id=1,
        error_count=0,
        created_at=datetime.now(UTC),
    )

    assert body.compliance_status == "unverified"
    assert body.compliant is False


def test_as_imported_export_is_not_a_compliance_target(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """取り込んだ構成のままの出力は、特定の仕様への準拠判定対象にしない。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    body = run_export(client, db_session, dataset, target_spec="as_imported")

    assert body["error_count"] == 0
    assert body["compliance_status"] == "not_applicable"
    assert body["compliant"] is False


def test_export_validates_against_the_target_spec(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """Dataset の検証プロファイルではなく、出力先の仕様で検証する。"""
    dataset = import_feed(db_session, project, "mini_feed_international", tmp_path)
    assert dataset.validation_profile == "international"

    body = run_export(client, db_session, dataset, target_spec="gtfs_jp_4")

    assert body["error_count"] > 0
    assert body["compliance_status"] == "errors"
    assert body["compliant"] is False


def test_viewer_cannot_export(
    db_client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """出力は editor 以上。ダウンロードは viewer にも開く（確認は閲覧である）。"""
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    login_as(db_client, db_session, username="viewer_export", role="viewer")

    assert db_client.post(f"/api/datasets/{dataset.id}/exports", json={}).status_code == 403
    assert db_client.get(f"/api/datasets/{dataset.id}/exports").status_code == 200


# =============================================================================
# 未知ファイル（Tier D）の引き継ぎ（設計書 D-15）
# =============================================================================
def test_unknown_files_are_copied_from_the_original(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**仕様として扱っていないファイルを失わない**（要件6 / 設計書 D-15）。

    Flex のような未知ファイルは DB に実体を持たないので、原本 ZIP から写す
    しかない。写せていることを実データ相当で確かめる。
    """
    # 原本に未知ファイルを足した ZIP を作る
    base = build_zip("mini_feed_jp4", tmp_path / "base.zip")
    source = tmp_path / "with_unknown.zip"
    with zipfile.ZipFile(base) as original, zipfile.ZipFile(source, "w") as target:
        for name in original.namelist():
            target.writestr(name, original.read(name))
        target.writestr("locations.geojson", '{"type":"FeatureCollection","features":[]}')

    dataset = Dataset(
        project_id=project.id, name="未知ファイル", source_type="upload", status="ready"
    )
    db_session.add(dataset)
    db_session.flush()
    with SafeZipArchive(source) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)

    # 原本を file-store へ置く（Export はここから写す）
    store = FileStore()
    stored = store.save_stream(
        store.original_zip_path(dataset.id, "with_unknown.zip", generation="test"),
        iter([source.read_bytes()]),
    )
    dataset.original_file_path = stored.relative_path
    db_session.flush()

    exported = tmp_path / "passthrough.zip"
    outcome = export_to_zip(
        db_session,
        dataset,
        exported,
        target_spec="as_imported",
        profile="gtfs_jp_4",
        original_zip=store.root / stored.relative_path,
    )

    assert "locations.geojson" in outcome.passthrough_files
    with zipfile.ZipFile(exported) as archive:
        assert "locations.geojson" in archive.namelist()
        assert archive.read("locations.geojson").startswith(b'{"type"')


def test_missing_original_blocks_export_up_front(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**原本が無いのに未知ファイルを含む Dataset は、始める前に断る。**

    Job を無駄に走らせないため、`POST` の時点で 409 にする（API 設計 5-3）。
    """
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)
    # 列は TEXT[] なので ORM で入れる（配列リテラルを手で書かない）
    db_session.add(
        DatasetFile(
            dataset_id=dataset.id,
            filename="locations.geojson",
            present=True,
            recognized=False,
        )
    )
    dataset.has_passthrough_extensions = True
    dataset.original_file_path = None
    db_session.flush()

    response = client.post(f"/api/datasets/{dataset.id}/exports", json={})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "PASSTHROUGH_UNAVAILABLE"


# =============================================================================
# ERROR での出力を禁止する設定（設計書 G-3 / API 設計 5-3）
# =============================================================================
def test_editor_cannot_ignore_errors(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**`ignore_errors` は admin だけ。**

    ERROR での出力を禁止した環境で editor が自分で解除できては、その設定に
    意味が無い（API 設計 5-3）。
    """
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    response = client.post(f"/api/datasets/{dataset.id}/exports", json={"ignore_errors": True})

    assert response.status_code == 403, response.text


def test_block_on_error_stops_the_export(
    db_session: Session, project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """禁止する設定の環境では ERROR で止まり、`ignore_errors` で越えられる。"""
    dataset = import_feed(db_session, project, "mini_feed_broken", tmp_path)
    actor = make_user(db_session, username="admin_block", role="admin")

    settings = get_settings()
    monkeypatch.setattr(settings, "export_block_on_error", True)

    with pytest.raises(ConflictError) as failure:
        export_service.create_export(db_session, dataset, actor=actor)
    assert failure.value.code == "GTFS_VALIDATION_ERROR"

    # 「検査を省く」でも止まる（省けば ERROR の件数が分からず素通りしていた）
    with pytest.raises(ConflictError) as skipped:
        export_service.create_export(db_session, dataset, skip_validation=True, actor=actor)
    assert skipped.value.code == "GTFS_VALIDATION_ERROR"

    # 管理者が明示的に無視した場合は出力する（実運用を塞がない）
    export = export_service.create_export(db_session, dataset, ignore_errors=True, actor=actor)
    assert export.status == "ready"
    assert export.error_count > 0


def test_renaming_a_service_id_follows_everywhere(
    client: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**運行日 ID の改名は「1 か所直せば全部追従する」**（要件28）。

    便は `service_pk`（内部 ID）で運行日を指しているので、名前を変えても
    結びつきは切れない。画面から改名して、出力の calendar.txt / calendar_dates.txt /
    trips.txt すべてが新しい名前になることを確かめる。

    ここが通らないなら「改名は禁止」と画面に出す必要がある。通るなら、
    利用者は運行日 ID の一覧で名前を直せばよい。
    """
    dataset = import_feed(db_session, project, "mini_feed_jp4", tmp_path)

    row = client.get(f"/api/datasets/{dataset.id}/services").json()["items"][0]
    before = str(row["service_id"])

    renamed = client.patch(
        f"/api/datasets/{dataset.id}/services/{row['pk']}",
        json={"version": row["version"], "service_id": "平日ダイヤ"},
    )
    assert renamed.status_code == 200, renamed.text

    # 便の一覧も新しい名前で見える（参照は pk なので付け替えは要らない）
    trips = client.get(f"/api/datasets/{dataset.id}/trips", params={"page_size": 5}).json()
    assert trips["items"][0]["service_id"]["service_id"] == "平日ダイヤ"

    exported = tmp_path / "renamed.zip"
    export_to_zip(db_session, dataset, exported, target_spec="as_imported", profile="gtfs_jp_4")

    with zipfile.ZipFile(exported) as archive:
        names = set(archive.namelist())
        calendar = archive.read("calendar.txt").decode("utf-8-sig")
        trips_csv = archive.read("trips.txt").decode("utf-8-sig")
        dates = (
            archive.read("calendar_dates.txt").decode("utf-8-sig")
            if "calendar_dates.txt" in names
            else ""
        )

    assert "平日ダイヤ" in calendar
    assert "平日ダイヤ" in trips_csv
    assert before not in calendar
    assert before not in trips_csv
    if dates:
        assert before not in dates


# =============================================================================
# 外部 GTFS Validator（MobilityData）
# =============================================================================
@pytest.mark.skipif(
    not os.environ.get("GTFS_VALIDATOR_JAR"),
    reason="GTFS_VALIDATOR_JAR 未設定（CI の外部 Validator ジョブで実行）",
)
@pytest.mark.parametrize("fixture", ["mini_feed_jp4", "mini_feed_jp3"])
def test_jp4_export_passes_mobilitydata_validator(
    db_session: Session, project: Project, tmp_path: Path, fixture: str
) -> None:
    """Export した GTFS-JP 4.0 ZIP を独立した外部 Validator で確かめる。"""
    jar = Path(os.environ["GTFS_VALIDATOR_JAR"])
    assert jar.is_file(), f"Validator の jar がありません: {jar}"
    java = shutil.which("java")
    assert java is not None, "java が見つかりません"

    dataset = import_feed(db_session, project, fixture, tmp_path)
    exported = tmp_path / f"{fixture}-jp4.zip"
    export_to_zip(db_session, dataset, exported, target_spec="gtfs_jp_4", profile="gtfs_jp_4")
    out_dir = tmp_path / f"validator-{fixture}"

    completed = subprocess.run(  # noqa: S603 - jar は CI が固定 URL から取得したもの
        [java, "-jar", str(jar), "-i", str(exported), "-o", str(out_dir)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    report_path = out_dir / "report.json"
    assert report_path.is_file(), (
        f"Validator のレポートが出ませんでした: rc={completed.returncode}\n"
        f"stdout={completed.stdout[-2000:]}\nstderr={completed.stderr[-2000:]}"
    )
    system_path = out_dir / "system_errors.json"
    if system_path.is_file():
        system_errors = json.loads(system_path.read_text(encoding="utf-8"))
        assert system_errors.get("notices", []) == [], system_errors

    report = json.loads(report_path.read_text(encoding="utf-8"))
    errors = [notice for notice in report.get("notices", []) if notice.get("severity") == "ERROR"]
    assert errors == [], json.dumps(errors, ensure_ascii=False)
