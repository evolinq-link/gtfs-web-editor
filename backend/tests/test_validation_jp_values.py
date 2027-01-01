"""GTFS-JP 第4.0版の「値の設定方法」に書かれた規則の検証（rules_jp.py）。

仕様は §9 で、ファイル・フィールドの区分に加えて本文中の「必須」の記述に従う
ことも適合の条件としている。正しいフィード（mini_feed_jp4）を取り込んでから
DB の値を 1 か所ずつ崩し、その規則だけが指摘することを確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector, Severity
from app.gtfs.loader.importer import GtfsImporter, ImportResult
from app.gtfs.spec import get_spec
from app.gtfs.validation.codes import Code
from app.gtfs.validation.context import ValidationContext
from app.gtfs.validation.runner import run_validation
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db

NEW_CODES = {
    Code.JP_FIRST_LAST_TIME_MISMATCH,
    Code.JP_ZONE_ID_REQUIRED,
    Code.JP_ZONE_ID_NOT_ALLOWED,
    Code.JP_PARENT_STATION_REQUIRED,
    Code.JP_PARENT_STATION_NOT_ALLOWED,
    Code.JP_ROUTE_TEXT_COLOR_PAIR,
    Code.JP_FIXED_VALUE,
    Code.JP_LANGUAGE_NOT_JA,
    Code.JP_SHORT_FEED_PERIOD,
    Code.JP_LANGUAGE_CODE_CASE,
}


@pytest.fixture
def imported(db_session: Session, tmp_path: Path) -> tuple[Dataset, ImportResult]:
    project = make_project(db_session, name="値の規則")
    db_session.add(project)
    db_session.flush()
    dataset = Dataset(project_id=project.id, name="feed", source_type="upload", status="created")
    db_session.add(dataset)
    db_session.flush()
    with SafeZipArchive(build_zip("mini_feed_jp4", tmp_path / "feed.zip")) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, dataset, result)
    return dataset, result


def validate(
    session: Session, imported: tuple[Dataset, ImportResult], profile: str = "gtfs_jp_4"
) -> dict[str, Severity]:
    dataset, result = imported
    collector = IssueCollector()
    run_validation(
        ValidationContext(
            session=session,
            dataset_id=dataset.id,
            spec=get_spec(profile),
            collector=collector,
            present_files=frozenset({*result.file_metas, *result.unknown_files}),
            file_metas=result.file_metas,
            row_counts=result.row_counts,
            gtfs_jp_version=result.version.version,
        )
    )
    return {issue.code: issue.severity for issue in collector.issues if issue.code in NEW_CODES}


def run_sql(session: Session, dataset: Dataset, sql: str) -> None:
    session.execute(text(sql), {"ds": dataset.id})
    session.flush()


def test_valid_feed_hits_none_of_the_value_rules(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    assert validate(db_session, imported) == {}


def test_first_and_last_stop_need_equal_times(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        """
        UPDATE stop_times SET departure_time = arrival_time + 60
         WHERE stop_sequence = 1
           AND trip_pk = (SELECT pk FROM trips WHERE dataset_id = :ds AND trip_id = 'T1')
        """,
    )
    assert validate(db_session, imported)[Code.JP_FIRST_LAST_TIME_MISMATCH] is Severity.ERROR


def test_zone_fares_need_zone_ids_on_platforms_only(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    # 距離制・ゾーン制の運賃にする（fare_rules が origin_id を使う）
    run_sql(
        db_session,
        dataset,
        """
        INSERT INTO fare_rules (dataset_id, fare_pk, raw_fare_id, origin_id, destination_id)
        SELECT :ds, pk, fare_id, 'Z1', 'Z2' FROM fare_attributes WHERE dataset_id = :ds
        """,
    )
    run_sql(
        db_session,
        dataset,
        "UPDATE stops SET zone_id = NULL WHERE dataset_id = :ds AND stop_id = 'S2'",
    )
    run_sql(
        db_session,
        dataset,
        "UPDATE stops SET zone_id = 'Z9' WHERE dataset_id = :ds AND stop_id = 'ST'",
    )

    codes = validate(db_session, imported)
    assert codes[Code.JP_ZONE_ID_REQUIRED] is Severity.ERROR
    assert codes[Code.JP_ZONE_ID_NOT_ALLOWED] is Severity.ERROR


def test_parent_station_rules_apply_from_version_4(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        """
        UPDATE stops SET location_type = 2, parent_station_pk = NULL, raw_parent_station = NULL
         WHERE dataset_id = :ds AND stop_id = 'S2'
        """,
    )
    assert validate(db_session, imported)[Code.JP_PARENT_STATION_REQUIRED] is Severity.ERROR
    # 第3版では parent_station は任意
    assert Code.JP_PARENT_STATION_REQUIRED not in validate(db_session, imported, "gtfs_jp_3")


def test_route_color_needs_a_text_color(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(db_session, dataset, "UPDATE routes SET route_text_color = NULL WHERE dataset_id = :ds")
    assert validate(db_session, imported)[Code.JP_ROUTE_TEXT_COLOR_PAIR] is Severity.ERROR


def test_fixed_values_and_language(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        "UPDATE agency SET agency_timezone = 'Asia/Seoul', agency_lang = 'en' "
        "WHERE dataset_id = :ds",
    )
    codes = validate(db_session, imported)
    assert codes[Code.JP_FIXED_VALUE] is Severity.ERROR
    assert codes[Code.JP_LANGUAGE_NOT_JA] is Severity.WARNING


def test_short_feed_period_is_warned(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        "UPDATE feed_info SET feed_end_date = feed_start_date + 6 WHERE dataset_id = :ds",
    )
    assert validate(db_session, imported)[Code.JP_SHORT_FEED_PERIOD] is Severity.WARNING


def test_reading_language_code_case_is_warned(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        "UPDATE translations SET language = 'ja-hrkt' "
        "WHERE dataset_id = :ds AND language = 'ja-Hrkt'",
    )
    assert validate(db_session, imported)[Code.JP_LANGUAGE_CODE_CASE] is Severity.WARNING


def issue_columns(
    session: Session, imported: tuple[Dataset, ImportResult], code: str
) -> set[str | None]:
    """指摘が付いた列。同じコードの別の分岐を区別するのに使う。"""
    dataset, result = imported
    collector = IssueCollector()
    run_validation(
        ValidationContext(
            session=session,
            dataset_id=dataset.id,
            spec=get_spec("gtfs_jp_4"),
            collector=collector,
            present_files=frozenset({*result.file_metas, *result.unknown_files}),
            file_metas=result.file_metas,
            row_counts=result.row_counts,
            gtfs_jp_version=result.version.version,
        )
    )
    return {issue.column_name for issue in collector.issues if issue.code == code}


def test_station_must_not_have_a_parent_station(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        "UPDATE stops SET raw_parent_station = 'S1' WHERE dataset_id = :ds AND location_type = 1",
    )
    assert validate(db_session, imported)[Code.JP_PARENT_STATION_NOT_ALLOWED] is Severity.ERROR


def test_currency_must_be_jpy(db_session: Session, imported: tuple[Dataset, ImportResult]) -> None:
    dataset, _ = imported
    run_sql(
        db_session,
        dataset,
        "UPDATE fare_attributes SET currency_type = 'USD' WHERE dataset_id = :ds",
    )
    assert validate(db_session, imported)[Code.JP_FIXED_VALUE] is Severity.ERROR
    assert issue_columns(db_session, imported, Code.JP_FIXED_VALUE) == {"currency_type"}


def test_feed_lang_should_be_ja(
    db_session: Session, imported: tuple[Dataset, ImportResult]
) -> None:
    dataset, _ = imported
    run_sql(db_session, dataset, "UPDATE feed_info SET feed_lang = 'en' WHERE dataset_id = :ds")
    assert validate(db_session, imported)[Code.JP_LANGUAGE_NOT_JA] is Severity.WARNING
    assert issue_columns(db_session, imported, Code.JP_LANGUAGE_NOT_JA) == {"feed_lang"}
