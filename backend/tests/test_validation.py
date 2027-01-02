"""Validation のテスト（要件12 / 設計書 A-5-5）。

**GTFS-JP 固有ルールが国際標準では適用されないこと**を含めて検証する。
これが崩れると、国際標準のフィードが JP 固有 ERROR で埋もれる。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.spec import Severity, get_spec
from app.gtfs.validation.codes import Code
from app.gtfs.validation.context import ValidationContext
from app.gtfs.validation.runner import describe_rules, run_validation
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, DatasetFile
from app.models.gtfs.optional import FeedInfo, Transfer
from app.models.validation import ValidationIssue
from app.services import import_service, validation_service
from tests.conftest import requires_db
from tests.factories import make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="検証テスト")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="created")
    db_session.add(ds)
    db_session.flush()
    return ds


def import_and_validate(
    session: Session,
    dataset: Dataset,
    feed_name: str,
    tmp_path: Path,
    *,
    profile: str = "gtfs_jp_4",
) -> IssueCollector:
    """取り込んでから検証する。指摘は 1 つの collector に集まる。"""
    zip_path = build_zip(feed_name, tmp_path / f"{feed_name}.zip")
    collector = IssueCollector()

    with SafeZipArchive(zip_path) as archive:
        importer = GtfsImporter(
            session,
            dataset_id=dataset.id,
            archive=archive,
            collector=collector,
            profile=profile,
        )
        result = importer.run()
        present = frozenset({*result.file_metas, *result.unknown_files})

    # 再検証は dataset_files と row_counts から文脈を復元するため、
    # 本番と同じ経路でメタを書く。ここを省くと「再検証したら全ファイルが
    # 無いことになる」という、本番では起きない失敗をテストが作ってしまう。
    import_service.apply_import_result(session, dataset, result)

    ctx = ValidationContext(
        session=session,
        dataset_id=dataset.id,
        spec=get_spec(profile),
        collector=collector,
        present_files=present,
        file_metas=result.file_metas,
        row_counts=result.row_counts,
        gtfs_jp_version=result.version.version,
    )
    run_validation(ctx)
    return collector


def codes_of(collector: IssueCollector) -> set[str]:
    return {issue.code for issue in collector.issues}


def _custom_fixture_zip(
    tmp_path: Path,
    *,
    remove: set[str] | None = None,
    replace: dict[str, str] | None = None,
    add: dict[str, str] | None = None,
) -> Path:
    base = build_zip("mini_feed_jp4", tmp_path / "base.zip")
    custom = tmp_path / "custom.zip"
    with (
        zipfile.ZipFile(base) as source,
        zipfile.ZipFile(custom, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            if remove and name in remove:
                continue
            content = (replace or {}).get(name)
            target.writestr(name, content if content is not None else source.read(name))
        for name, content in (add or {}).items():
            target.writestr(name, content)
    return custom


def _validate_zip(
    session: Session,
    dataset: Dataset,
    zip_path: Path,
    *,
    profile: str = "gtfs_jp_4",
    fare_attributes_exempt: bool = False,
) -> IssueCollector:
    collector = IssueCollector()
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            session,
            dataset_id=dataset.id,
            archive=archive,
            collector=collector,
            profile=profile,
        ).run()
        present = frozenset({*result.file_metas, *result.unknown_files})
    import_service.apply_import_result(session, dataset, result)
    dataset.fare_attributes_exempt = fare_attributes_exempt
    session.flush()
    run_validation(
        ValidationContext(
            session=session,
            dataset_id=dataset.id,
            spec=get_spec(profile),
            collector=collector,
            present_files=present,
            file_metas=result.file_metas,
            row_counts=result.row_counts,
            gtfs_jp_version=result.version.version,
            fare_attributes_exempt=fare_attributes_exempt,
        )
    )
    return collector


# =============================================================================
# 正常なフィード
# =============================================================================
def test_valid_jp4_feed_has_no_errors(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**正しい GTFS-JP フィードで ERROR が出ないこと。**

    ここが崩れると、正常なデータでも「壊れている」と表示されてしまう。
    """
    collector = import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    errors = [issue for issue in collector.issues if issue.severity is Severity.ERROR]
    assert errors == [], f"予期しない ERROR: {[(i.code, i.message) for i in errors]}"


def test_valid_feed_reports_missing_optional_files_as_warning(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """transfers.txt は GTFS-JP で推奨。無ければ WARNING（ERROR ではない）。"""
    collector = import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    warnings = [
        issue
        for issue in collector.issues
        if issue.code == Code.MISSING_RECOMMENDED_FILE and issue.filename == "transfers.txt"
    ]
    assert len(warnings) == 1
    assert warnings[0].severity is Severity.WARNING


# =============================================================================
# GTFS-JP 固有ルール（設計書 A-5-5）
# =============================================================================
def test_missing_stop_name_reading_is_error(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**停留所名の読み仮名（ja-Hrkt）の欠落は ERROR。**

    GTFS-JP の必須要件で、50 音検索に使われる。
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    # 読み仮名を 1 件消して再検証する
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds "
            "AND table_name = 'stops' AND language = 'ja-Hrkt' AND record_id = 'S2'"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    issues = db_session.execute(
        text(
            "SELECT entity_gtfs_id, severity FROM validation_issues "
            "WHERE run_id = :run AND code = :code"
        ),
        {"run": run.id, "code": Code.JP_MISSING_STOP_NAME_READING.value},
    ).all()

    assert [(row[0], row[1]) for row in issues] == [("S2", "ERROR")]


def test_english_translation_missing_is_warning(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text("DELETE FROM translations WHERE dataset_id = :ds AND language = 'en'"),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text("SELECT severity FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": run.id, "code": Code.JP_MISSING_ENGLISH_TRANSLATION.value},
    ).first()

    assert row is not None
    assert row[0] == "WARNING"


def test_jp_rules_not_applied_to_international_profile(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**国際標準プロファイルでは JP 固有ルールを適用しない。**

    国際標準のフィードには translations.txt が無いのが普通であり、
    JP 固有 ERROR を出すと本当の問題が埋もれる（設計書 A-5-5）。
    """
    collector = import_and_validate(
        db_session, dataset, "mini_feed_international", tmp_path, profile="international"
    )

    jp_codes = {code for code in codes_of(collector) if code.startswith("JP_")}
    assert jp_codes == set()

    errors = [issue for issue in collector.issues if issue.severity is Severity.ERROR]
    assert errors == [], f"予期しない ERROR: {[(i.code, i.message) for i in errors]}"


def test_international_feed_under_jp_profile_reports_missing_files(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**同じフィードでもプロファイルで結果が変わる**（設計書 A-5-6）。

    これが「旧版 → 第4.0版の移行チェックリスト」として機能する仕組みである。
    """
    collector = import_and_validate(
        db_session, dataset, "mini_feed_international", tmp_path, profile="gtfs_jp_4"
    )

    codes = codes_of(collector)
    # GTFS-JP では必須（国際標準では任意）
    assert Code.MISSING_REQUIRED_FILE in codes
    missing = {
        issue.filename for issue in collector.issues if issue.code == Code.MISSING_REQUIRED_FILE
    }
    assert {"translations.txt", "fare_attributes.txt"} <= missing


def test_deprecated_extension_file_is_info_under_jp4(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    collector = import_and_validate(db_session, dataset, "mini_feed_jp3", tmp_path)

    infos = [issue for issue in collector.issues if issue.code == Code.JP_DEPRECATED_EXTENSION_FILE]
    assert infos
    assert all(issue.severity is Severity.INFO for issue in infos)


def test_parent_route_semantics_info_for_jp2(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**版によって意味が変わる項目を通知する**（設計書 A-5-0）。値は変換しない。"""
    collector = import_and_validate(
        db_session, dataset, "mini_feed_jp2", tmp_path, profile="gtfs_jp_3"
    )

    assert Code.JP_PARENT_ROUTE_ID_SEMANTICS in codes_of(collector)

    # 値は書き換えられていない
    value = db_session.execute(
        text("SELECT jp_parent_route_id FROM routes WHERE dataset_id = :ds"),
        {"ds": dataset.id},
    ).scalar()
    assert value == "100"


def test_unnecessary_field_is_info(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    """GTFS-JP で「不要」な列が設定されていれば INFO。値は破棄しない（要件6）。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    # stops.txt に tts_stop_name 列を持つフィードを模す
    db_session.execute(
        text(
            "UPDATE dataset_files SET header_columns = header_columns || '{tts_stop_name}' "
            "WHERE dataset_id = :ds AND filename = 'stops.txt'"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text(
            "SELECT severity, column_name FROM validation_issues "
            "WHERE run_id = :run AND code = :code"
        ),
        {"run": run.id, "code": Code.JP_UNNECESSARY_FIELD.value},
    ).first()

    assert row is not None
    assert row[0] == "INFO"
    assert row[1] == "tts_stop_name"


def test_shapes_required_when_continuous_pickup_set(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """フリー乗降があるのに shapes.txt が無い → ERROR（条件付必須）。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text("UPDATE routes SET continuous_pickup = 0 WHERE dataset_id = :ds"),
        {"ds": dataset.id},
    )
    # **「ファイルが無い」= 台帳にも行にも無い状態。** 台帳の行だけ消しても、
    # 形状の行が残っていれば Export は shapes.txt を書く（設計書 E-11 の
    # `_files_with_rows`）。データごと消して初めて「無い」になる
    db_session.execute(
        text("UPDATE trips SET shape_pk = NULL WHERE dataset_id = :ds"), {"ds": dataset.id}
    )
    db_session.execute(
        text(
            "DELETE FROM shape_points WHERE shape_pk IN "
            "(SELECT pk FROM shapes WHERE dataset_id = :ds)"
        ),
        {"ds": dataset.id},
    )
    db_session.execute(text("DELETE FROM shapes WHERE dataset_id = :ds"), {"ds": dataset.id})
    db_session.execute(
        text("DELETE FROM dataset_files WHERE dataset_id = :ds AND filename = 'shapes.txt'"),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text("SELECT severity FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": run.id, "code": Code.JP_SHAPES_REQUIRED_FOR_CONTINUOUS.value},
    ).first()

    assert row is not None
    assert row[0] == "ERROR"


def test_fare_rules_required_when_multiple_prices(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """運賃が複数種類あるのに fare_rules.txt が無い → ERROR。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text(
            "INSERT INTO fare_attributes "
            "(dataset_id, fare_id, price, currency_type, payment_method, extra_fields, version) "
            "VALUES (:ds, 'F2', 300, 'JPY', 0, '{}', 1)"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text("SELECT severity FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": run.id, "code": Code.JP_FARE_RULES_REQUIRED.value},
    ).first()

    assert row is not None
    assert row[0] == "ERROR"


# =============================================================================
# 論理整合性
# =============================================================================
def test_broken_feed_reports_logical_issues(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    collector = import_and_validate(db_session, dataset, "mini_feed_broken", tmp_path)
    codes = codes_of(collector)

    assert Code.STOP_WITHOUT_COORDINATES in codes
    assert Code.UNRESOLVED_ROUTE_ID in codes
    assert Code.TRIP_WITHOUT_STOP_TIMES in codes


def test_stop_time_ordering_is_checked(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """時刻の逆行を検出する。秒の整数なので 24 時間超をまたいでも誤検出しない。"""
    collector = import_and_validate(db_session, dataset, "mini_feed_broken", tmp_path)

    assert Code.STOP_TIME_DECREASING in codes_of(collector)


def test_over_midnight_trip_is_not_flagged_as_decreasing(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**深夜便を逆行と誤判定しないこと。**

    TIME 型なら `23:50 → 00:10` が逆行に見える。秒で持っているからこそ
    `24:50 → 25:30` が正しく増加として扱われる。
    """
    collector = import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    decreasing = [issue for issue in collector.issues if issue.code == Code.STOP_TIME_DECREASING]
    assert decreasing == []


def test_service_without_definition_is_error(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """calendar にも calendar_dates にも定義が無い service（要件12）。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text(
            "INSERT INTO services (dataset_id, service_id, source, extra_fields, version) "
            "VALUES (:ds, 'ORPHAN', 'calendar', '{}', 1)"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text("SELECT entity_gtfs_id FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": run.id, "code": Code.SERVICE_WITHOUT_CALENDAR.value},
    ).first()

    assert row is not None
    assert row[0] == "ORPHAN"


# =============================================================================
# 保存と打ち切り
# =============================================================================
def test_validation_run_is_persisted(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    assert run.profile == "gtfs_jp_4"
    assert run.validator_version
    assert run.finished_at is not None
    assert dataset.latest_validation_run_id == run.id
    # ERROR が無ければ ready
    assert dataset.status == "ready"


def test_validation_run_accepts_explicit_profile_override(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """手動チェックは指定した GTFS 規格で実行できる。

    実行結果の profile は指定した版になり、Dataset の設定は変更しない。
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)
    assert dataset.validation_profile == "gtfs_jp_4"

    run = validation_service.validate_dataset(
        db_session, dataset, trigger="manual", profile="gtfs_jp_3"
    )

    assert run.profile == "gtfs_jp_3"
    assert dataset.latest_validation_run_id == run.id
    assert dataset.validation_profile == "gtfs_jp_4"


def test_dataset_status_reflects_errors(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """ERROR があれば validation_error。**それでも閲覧・編集はできる**（要件12）。"""
    import_and_validate(db_session, dataset, "mini_feed_broken", tmp_path)

    from app.services import validation_service

    validation_service.validate_dataset(db_session, dataset, trigger="manual")

    assert dataset.status == "validation_error"
    assert dataset.is_readonly is False


def test_issue_limit_per_code_is_recorded(db_session: Session, dataset: Dataset) -> None:
    """**打ち切りを隠さない**（設計書 E-5）。

    「214 件」と表示しているものが実は打ち切られている、を避ける。
    """
    collector = IssueCollector(max_per_code=3)
    for index in range(10):
        collector.error(Code.DUPLICATE_ID, f"重複 {index}")

    assert len(collector.issues) == 3
    # 件数は総数を返す
    assert collector.error_count == 10

    truncated = collector.truncated()
    assert len(truncated) == 1
    assert truncated[0].stored == 3
    assert truncated[0].total == 10


def test_international_conditionals_with_flex_and_transfers(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)
    db_session.execute(
        text("""
        UPDATE stop_times AS st
           SET arrival_time = NULL, departure_time = NULL, timepoint = 1,
                   extra_fields = CASE WHEN st.stop_sequence = 1
                   THEN '{"start_pickup_drop_off_window":"07:00:00"}'::jsonb
                       ELSE st.extra_fields END
          FROM trips AS t
         WHERE t.pk = st.trip_pk AND t.dataset_id = :ds
               AND t.trip_id = 'T1' AND st.stop_sequence IN (1, 2)
        """),
        {"ds": dataset.id},
    )
    db_session.execute(
        text("INSERT INTO transfers (dataset_id, transfer_type) VALUES (:ds, 2), (:ds, 4)"),
        {"ds": dataset.id},
    )
    ctx = validation_service.build_context(db_session, dataset, profile="international")
    ctx.present_files -= {"feed_info.txt"}
    run_validation(ctx)

    issues = ctx.collector.issues
    assert Code.FEED_INFO_REQUIRED_FOR_TRANSLATIONS in codes_of(ctx.collector)
    assert sum(issue.code == Code.MISSING_TIMEPOINT_TIME for issue in issues) == 1
    assert Code.MISSING_FIRST_LAST_TIME not in codes_of(ctx.collector)
    assert {
        issue.column_name for issue in issues if issue.code == Code.TRANSFER_REQUIRED_FIELD
    } == {"from_stop_id", "to_stop_id", "min_transfer_time", "from_trip_id", "to_trip_id"}
    assert "VALIDATION_RULE_FAILED" not in codes_of(ctx.collector)


def test_describe_rules_excludes_jp_for_international() -> None:
    jp_rules = {entry["code"] for entry in describe_rules("gtfs_jp_4")}
    intl_rules = {entry["code"] for entry in describe_rules("international")}

    assert any(code.startswith("JP_") for code in jp_rules)
    assert not any(code.startswith("JP_") for code in intl_rules)


def test_networks_prohibited_when_routes_have_network_id(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """`routes.network_id` があるのに networks.txt がある → ERROR（条件付禁止）。

    仕様書 8.2 Fares V2 の規定。**両方あると運賃の解釈が二重になる。**
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text("UPDATE routes SET network_id = 'N1' WHERE dataset_id = :ds"),
        {"ds": dataset.id},
    )
    # networks.txt が存在するフィードを模す（Tier D として記録される）
    db_session.execute(
        text(
            "INSERT INTO dataset_files (dataset_id, filename, present, recognized) "
            "VALUES (:ds, 'networks.txt', true, false)"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text(
            "SELECT severity, filename FROM validation_issues WHERE run_id = :run AND code = :code"
        ),
        {"run": run.id, "code": Code.JP_NETWORKS_PROHIBITED.value},
    ).first()

    assert row is not None
    assert row[0] == "ERROR"
    assert row[1] == "networks.txt"


def test_networks_is_allowed_when_no_route_has_network_id(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """network_id を使っていなければ networks.txt があっても指摘しない。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    db_session.execute(
        text(
            "INSERT INTO dataset_files (dataset_id, filename, present, recognized) "
            "VALUES (:ds, 'networks.txt', true, false)"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text("SELECT 1 FROM validation_issues WHERE run_id = :run AND code = :code"),
        {"run": run.id, "code": Code.JP_NETWORKS_PROHIBITED.value},
    ).first()

    assert row is None


def test_levels_required_when_pathways_have_elevator(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """pathways にエレベーターがあるのに levels.txt が無い → ERROR（条件付必須）。"""
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    stop_pks = (
        db_session.execute(
            text("SELECT pk FROM stops WHERE dataset_id = :ds ORDER BY pk LIMIT 2"),
            {"ds": dataset.id},
        )
        .scalars()
        .all()
    )
    db_session.execute(
        text(
            "INSERT INTO pathways "
            "(dataset_id, pathway_id, from_stop_pk, to_stop_pk, pathway_mode, "
            " is_bidirectional, extra_fields, version) "
            "VALUES (:ds, 'P1', :a, :b, 5, 1, '{}', 1)"
        ),
        {"ds": dataset.id, "a": stop_pks[0], "b": stop_pks[1]},
    )
    # ルールは行数キャッシュを見てから SQL を撃つ（数百万行のテーブルへ
    # 無条件に COUNT(*) を投げないため）。生 SQL で入れた行はキャッシュに
    # 反映されないので、ここで揃える。
    dataset.row_counts = {**dataset.row_counts, "pathways": 1}
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    row = db_session.execute(
        text(
            "SELECT severity, filename FROM validation_issues WHERE run_id = :run AND code = :code"
        ),
        {"run": run.id, "code": Code.JP_LEVELS_REQUIRED_FOR_ELEVATOR.value},
    ).first()

    assert row is not None
    assert row[0] == "ERROR"
    assert row[1] == "levels.txt"


def test_recommended_reading_missing_is_warning(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """読み仮名が「推奨」の項目に翻訳が無ければ WARNING（設計書 A-5-5）。

    ERROR にしないのは、推奨項目の欠落で取り込みを止めないためである
    （必須の停留所名読み仮名は `JP_MISSING_STOP_NAME_READING` が ERROR で見る）。
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    # 推奨対象（route_long_name / trip_headsign 等）の読み仮名を全部消す
    db_session.execute(
        text(
            "DELETE FROM translations WHERE dataset_id = :ds AND language = 'ja-Hrkt' "
            "AND table_name <> 'stops'"
        ),
        {"ds": dataset.id},
    )
    db_session.flush()

    from app.services import validation_service

    run = validation_service.validate_dataset(db_session, dataset, trigger="manual")

    rows = db_session.execute(
        text(
            "SELECT severity, entity_table, column_name FROM validation_issues "
            "WHERE run_id = :run AND code = :code"
        ),
        {"run": run.id, "code": Code.JP_MISSING_RECOMMENDED_READING.value},
    ).all()

    assert rows
    assert {row[0] for row in rows} == {"WARNING"}


# =============================================================================
# 「直したのに指摘が消えない」を作らない（判定を Export に合わせる）
# =============================================================================
def test_recommended_column_clears_after_setting_a_value(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**画面で値を入れたら指摘が消える。**

    `MISSING_RECOMMENDED_COLUMN` は取り込み時のヘッダを見ていたため、
    設定画面で `feed_contact_email` を入れても消えなかった（消しようがない）。
    Export は値を持つ列を書き出すので、判定もそれに合わせる。
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)

    before = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    missing = {
        (issue.code, issue.column_name)
        for issue in db_session.scalars(
            select(ValidationIssue).where(ValidationIssue.run_id == before.id)
        )
    }
    assert ("MISSING_RECOMMENDED_COLUMN", "feed_contact_email") in missing

    # 設定画面と同じことをする（値を入れる）
    row = db_session.scalars(select(FeedInfo).where(FeedInfo.dataset_id == dataset.id)).one()
    row.feed_contact_email = "info@example.jp"
    db_session.flush()

    after = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    remaining = {
        (issue.code, issue.column_name)
        for issue in db_session.scalars(
            select(ValidationIssue).where(ValidationIssue.run_id == after.id)
        )
    }

    assert ("MISSING_RECOMMENDED_COLUMN", "feed_contact_email") not in remaining
    # **他の列の指摘は残る**（1 件入れたら全部消える、ではない）
    assert ("MISSING_RECOMMENDED_COLUMN", "feed_contact_url") in remaining


def test_empty_file_clears_after_adding_rows(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**Export が書かない空ファイルを「存在する」と扱わない。**

    取り込み時にヘッダだけだったファイル（台帳 0 件 + 行なし）は、Export では
    0 行ファイルとして ZIP から除かれる。Validation だけが「ファイルはあるが
    データ行がありません (EMPTY_FILE)」と指摘し続けると、出力 ZIP と食い違う。
    Export と同じく「無いファイル」として扱い、推奨ファイルなら欠落の
    WARNING にし、行を足せば消えることを確かめる。
    """
    import_and_validate(db_session, dataset, "mini_feed_jp4", tmp_path)
    db_session.add(
        DatasetFile(
            dataset_id=dataset.id,
            filename="transfers.txt",
            present=True,
            recognized=True,
            header_columns=["from_stop_id", "to_stop_id", "transfer_type"],
            unknown_columns=[],
            row_count=0,
        )
    )
    db_session.flush()

    before = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    codes_before = {
        issue.code
        for issue in db_session.scalars(
            select(ValidationIssue).where(
                ValidationIssue.run_id == before.id,
                ValidationIssue.filename == "transfers.txt",
            )
        )
    }
    assert "MISSING_RECOMMENDED_FILE" in codes_before
    assert "EMPTY_FILE" not in codes_before

    # 画面から乗換を 1 件足す（台帳は 0 のまま）
    db_session.add(Transfer(dataset_id=dataset.id, transfer_type=0))
    db_session.flush()

    after = validation_service.validate_dataset(db_session, dataset, trigger="manual")
    transfer_issues = {
        issue.code
        for issue in db_session.scalars(
            select(ValidationIssue).where(
                ValidationIssue.run_id == after.id,
                ValidationIssue.filename == "transfers.txt",
            )
        )
    }
    assert transfer_issues == set()


def test_jp3_profile_does_not_apply_jp4_only_requirements(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """第3版のデータは第3版の区分で検査する（v3 差分 3.2）。

    feed_version と feed_end_date は第3版では任意、第4.0版で必須になった。以前は
    第3版の検査も第4.0版の区分を使っており、これらが無いだけで ERROR になった。
    """
    import csv
    import io
    import zipfile

    from tests.gtfs_helpers import feed_dir

    drop = {"feed_info.txt": {"feed_version", "feed_end_date"}}
    zip_path = tmp_path / "v3_without_v4_fields.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for path in sorted(feed_dir("mini_feed_jp3").iterdir()):
            body = path.read_text(encoding="utf-8-sig")
            if path.name in drop:
                rows = list(csv.DictReader(io.StringIO(body)))
                fields = [name for name in rows[0] if name not in drop[path.name]]
                out = io.StringIO()
                writer = csv.DictWriter(out, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
                body = out.getvalue()
            archive.writestr(path.name, body)

    with SafeZipArchive(zip_path) as archive:
        importer = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_3",
        )
        result = importer.run()
    import_service.apply_import_result(db_session, dataset, result)

    def missing_columns(profile: str) -> set[str]:
        collector = IssueCollector()
        run_validation(
            ValidationContext(
                session=db_session,
                dataset_id=dataset.id,
                spec=get_spec(profile),
                collector=collector,
                present_files=frozenset({*result.file_metas, *result.unknown_files}),
                file_metas=result.file_metas,
                row_counts=result.row_counts,
                gtfs_jp_version=result.version.version,
            )
        )
        return {
            str(issue.column_name)
            for issue in collector.issues
            if issue.code == Code.MISSING_REQUIRED_COLUMN
        }

    assert not {"feed_version", "feed_end_date"} & missing_columns("gtfs_jp_3")
    assert {"feed_version", "feed_end_date"} <= missing_columns("gtfs_jp_4")


# =============================================================================
# 条件付必須の例外（GTFS-JP 4.0 8.2）
# =============================================================================
def test_stops_file_is_optional_for_flex_only_feed(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """固定乗降場を持たないデマンド型交通のみなら stops.txt は必須にしない。"""
    stop_times = (
        "\r\n".join(
            [
                "trip_id,location_group_id,start_pickup_drop_off_window,"
                "end_pickup_drop_off_window,stop_sequence",
                "T1,LG1,07:00:00,08:00:00,1",
                "T1,LG1,08:00:00,09:00:00,2",
                "T2,LG1,24:50:00,25:00:00,1",
                "T2,LG1,25:00:00,25:30:00,2",
            ]
        )
        + "\r\n"
    )
    zip_path = _custom_fixture_zip(
        tmp_path,
        remove={"stops.txt"},
        replace={"stop_times.txt": stop_times},
        add={"locations.geojson": '{"type":"FeatureCollection","features":[]}'},
    )

    collector = _validate_zip(db_session, dataset, zip_path)

    missing = [
        issue
        for issue in collector.issues
        if issue.code == Code.MISSING_REQUIRED_FILE and issue.filename == "stops.txt"
    ]
    assert missing == []


def test_stops_file_is_required_without_flex_files(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """Flex ファイルが無ければ、stops.txt の欠落は従来どおり ERROR。"""
    zip_path = _custom_fixture_zip(tmp_path, remove={"stops.txt"})

    collector = _validate_zip(db_session, dataset, zip_path)

    missing = [
        issue
        for issue in collector.issues
        if issue.code == Code.MISSING_REQUIRED_FILE and issue.filename == "stops.txt"
    ]
    assert len(missing) == 1
    assert missing[0].severity is Severity.ERROR


def test_fare_attributes_file_can_be_exempted_for_complex_fares(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """複雑な運賃のみの申告があるときだけ fare_attributes.txt の欠落を許す。"""
    zip_path = _custom_fixture_zip(tmp_path, remove={"fare_attributes.txt"})

    strict = _validate_zip(db_session, dataset, zip_path, fare_attributes_exempt=False)
    strict_missing = [
        issue
        for issue in strict.issues
        if issue.code == Code.MISSING_REQUIRED_FILE and issue.filename == "fare_attributes.txt"
    ]
    assert len(strict_missing) == 1
    assert strict_missing[0].severity is Severity.ERROR

    # フラグを付けると ERROR が消える（同じデータ・同じプロファイル）
    dataset.fare_attributes_exempt = True
    db_session.flush()
    relaxed = IssueCollector()
    ctx = validation_service.build_context(db_session, dataset, profile="gtfs_jp_4")
    ctx.collector = relaxed
    run_validation(ctx)
    relaxed_missing = [
        issue
        for issue in relaxed.issues
        if issue.code == Code.MISSING_REQUIRED_FILE and issue.filename == "fare_attributes.txt"
    ]
    assert relaxed_missing == []


def test_fare_attributes_exemption_does_not_apply_when_fare_rules_exist(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """fare_rules.txt があるなら fare_attributes.txt の欠落は例外にしない。"""
    zip_path = _custom_fixture_zip(
        tmp_path,
        remove={"fare_attributes.txt"},
        add={"fare_rules.txt": "fare_id,route_id\r\nF1,R1\r\n"},
    )

    collector = _validate_zip(db_session, dataset, zip_path, fare_attributes_exempt=True)

    missing = [
        issue
        for issue in collector.issues
        if issue.code == Code.MISSING_REQUIRED_FILE and issue.filename == "fare_attributes.txt"
    ]
    assert len(missing) == 1
    assert missing[0].severity is Severity.ERROR
