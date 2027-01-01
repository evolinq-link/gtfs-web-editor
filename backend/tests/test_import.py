"""GTFS 取り込みの統合テスト（要件9・11・12 / 設計書 G-1）。

**M3 の受入条件**を直接検証する。
  - mini_feed_jp4 / jp3 / jp2 を取り込める
  - 24 時間超時刻・未知列・BOM・quoted CSV・Shift_JIS が正しく扱われる
  - 壊れたフィードも取り込め、指摘として記録される（要件12）
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.gtfs_time import format_time
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter, ImportResult
from app.gtfs.validation.codes import Code
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from tests.conftest import requires_db
from tests.factories import make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="取り込み検証")
    db_session.add(project)
    db_session.flush()

    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="created")
    db_session.add(ds)
    db_session.flush()
    return ds


def import_feed(
    session: Session,
    dataset: Dataset,
    feed_name: str,
    tmp_path: Path,
    *,
    profile: str = "gtfs_jp_4",
) -> tuple[ImportResult, IssueCollector]:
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

    session.flush()
    return result, collector


def scalar(session: Session, sql: str, **params: object) -> object:
    return session.execute(text(sql), params).scalar()


# =============================================================================
# 第4.0版
# =============================================================================
def test_import_jp4_loads_all_tables(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    assert result.row_counts["agency"] == 1
    assert result.row_counts["stops"] == 4
    assert result.row_counts["routes"] == 1
    assert result.row_counts["services"] == 1
    assert result.row_counts["calendar"] == 1
    assert result.row_counts["calendar_dates"] == 2
    assert result.row_counts["shapes"] == 1
    assert result.row_counts["shape_points"] == 3
    assert result.row_counts["trips"] == 2
    assert result.row_counts["stop_times"] == 6
    assert result.row_counts["translations"] == 13
    assert result.row_counts["fare_attributes"] == 1
    assert result.row_counts["attributions"] == 1


def test_version_detected_as_jp4(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    assert result.version.version == "jp_4"
    assert result.version.confident is True
    assert result.version.reason


def test_over_24h_times_are_preserved(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**24 時間超の時刻が保たれること**（要件11）。深夜便の生死に関わる。"""
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    times = (
        db_session.execute(
            text(
                "SELECT st.arrival_time FROM stop_times st "
                "JOIN trips t ON t.pk = st.trip_pk "
                "WHERE t.dataset_id = :ds AND t.trip_id = 'T2' ORDER BY st.stop_sequence"
            ),
            {"ds": dataset.id},
        )
        .scalars()
        .all()
    )

    assert [format_time(value) for value in times] == ["24:50:00", "25:00:00", "25:30:00"]


def test_seconds_omitted_time_is_normalized(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """`7:05` は `07:05:00` として取り込まれる（設計書 G-2）。"""
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    value = scalar(
        db_session,
        "SELECT st.arrival_time FROM stop_times st JOIN trips t ON t.pk = st.trip_pk "
        "WHERE t.dataset_id = :ds AND t.trip_id = 'T1' AND st.stop_sequence = 2",
        ds=dataset.id,
    )
    assert format_time(int(value)) == "07:05:00"


def test_unknown_columns_are_kept_in_extra_fields(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**未知列を破棄しない**（要件6）。ラウンドトリップの前提。"""
    result, collector = import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    extra = scalar(
        db_session,
        "SELECT extra_fields->>'memo' FROM stops WHERE dataset_id = :ds AND stop_id = 'S1'",
        ds=dataset.id,
    )
    assert extra == "のりば1"

    # dataset_files に記録され、Export で元の位置へ戻せる
    assert result.file_metas["stops.txt"].unknown_columns == ["memo"]
    assert any(issue.code == Code.UNKNOWN_COLUMN for issue in collector.issues)


def test_quoted_value_with_comma_is_parsed(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    headsign = scalar(
        db_session,
        "SELECT trip_headsign FROM trips WHERE dataset_id = :ds AND trip_id = 'T1'",
        ds=dataset.id,
    )
    assert headsign == "中央病院（市役所経由）"


def test_bom_file_is_read(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    assert result.file_metas["feed_info.txt"].encoding == "utf-8-sig"
    publisher = scalar(
        db_session,
        "SELECT feed_publisher_name FROM feed_info WHERE dataset_id = :ds",
        ds=dataset.id,
    )
    assert publisher == "サンプル交通"


def test_parent_station_is_resolved(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    """自己参照は全行投入後に SQL 1 文で解決する。"""
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    row = db_session.execute(
        text(
            "SELECT p.stop_id, c.raw_parent_station FROM stops c "
            "JOIN stops p ON p.pk = c.parent_station_pk "
            "WHERE c.dataset_id = :ds AND c.stop_id = 'S1'"
        ),
        {"ds": dataset.id},
    ).one()

    assert row[0] == "ST"
    assert row[1] is None


def test_shape_geometry_is_built(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    """`shapes.geom` は表示用キャッシュとして生成される（設計書 D-8）。"""
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    row = db_session.execute(
        text(
            "SELECT point_count, geom_stale, total_distance_m, dist_unit, "
            "ST_NumPoints(geom) FROM shapes WHERE dataset_id = :ds"
        ),
        {"ds": dataset.id},
    ).one()

    point_count, stale, distance, unit, num_points = row
    assert point_count == 3
    assert stale is False
    assert distance > 900
    # shape_dist_traveled の最終値 1100 と測地距離が近いのでメートルと推定される
    assert unit == "m"
    assert num_points == 3


def test_feed_period_is_derived(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    assert result.feed_start_date == date(2026, 4, 1)
    assert result.feed_end_date == date(2026, 9, 30)


def test_services_are_created_from_union(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """calendar と calendar_dates の**和集合**から services を作る（設計書 D-7）。"""
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    row = db_session.execute(
        text("SELECT service_id, source FROM services WHERE dataset_id = :ds"),
        {"ds": dataset.id},
    ).one()

    assert row[0] == "WEEKDAY"
    assert row[1] == "both"


def test_jp_extension_fields_are_loaded(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    row = db_session.execute(
        text(
            "SELECT jp_pattern_id, jp_pattern_pk, jp_trip_desc, jp_trip_desc_symbol "
            "FROM trips WHERE dataset_id = :ds AND trip_id = 'T2'"
        ),
        {"ds": dataset.id},
    ).one()

    assert row[0] == "8"
    # **第4.0版ではマスタが無いのが正常**（設計書 D-9）
    assert row[1] is None
    assert row[2] == "学校休業日運休"
    assert row[3] == "▲"

    parent_route = scalar(
        db_session,
        "SELECT jp_parent_route_id FROM routes WHERE dataset_id = :ds",
        ds=dataset.id,
    )
    assert parent_route == "100"


# =============================================================================
# 第3版 / 第2版
# =============================================================================
def test_import_jp3_with_legacy_files(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**第3版の JP 拡張ファイルを読めること**（要件51-4）。

    第4.0版では作成不要だが、「読めなくてよい」わけではない。
    """
    result, collector = import_feed(db_session, dataset, "mini_feed_jp3", tmp_path)

    assert result.version.version == "jp_3"
    assert result.row_counts["jp_agency_info"] == 1
    assert result.row_counts["jp_offices"] == 1
    assert result.row_counts["jp_patterns"] == 1

    # マスタがあるので jp_pattern_pk / jp_office_pk が埋まる
    row = db_session.execute(
        text(
            "SELECT jp_pattern_pk, jp_office_pk FROM trips "
            "WHERE dataset_id = :ds AND trip_id = 'T1'"
        ),
        {"ds": dataset.id},
    ).one()
    assert row[0] is not None
    assert row[1] is not None

    codes = {issue.code for issue in collector.issues}
    assert Code.JP_DEPRECATED_EXTENSION_FILE in codes


def test_import_jp2_with_routes_jp(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(db_session, dataset, "mini_feed_jp2", tmp_path)

    assert result.version.version == "jp_2"
    assert result.row_counts["jp_route_info"] == 1

    row = db_session.execute(
        text(
            "SELECT origin_stop, destination_stop, route_update_date FROM jp_route_info "
            "WHERE dataset_id = :ds"
        ),
        {"ds": dataset.id},
    ).one()
    assert row[0] == "サンプル駅前"
    assert row[1] == "中央病院"
    assert row[2] == date(2026, 4, 1)


def test_import_international_feed(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    result, _ = import_feed(
        db_session, dataset, "mini_feed_international", tmp_path, profile="international"
    )

    assert result.version.version == "international"
    assert "translations" not in result.row_counts
    assert result.row_counts["trips"] == 2


def test_import_shift_jis_feed(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    """Shift_JIS の実データを読めること。読めずに弾くと取り込めない。"""
    result, collector = import_feed(db_session, dataset, "mini_feed_sjis", tmp_path)

    assert result.file_metas["stops.txt"].encoding == "cp932"
    name = scalar(
        db_session,
        "SELECT stop_name FROM stops WHERE dataset_id = :ds AND stop_id = 'S2'",
        ds=dataset.id,
    )
    assert name == "市役所前"

    # UTF-8 でないことは警告として伝える
    assert any(issue.code == Code.NON_UTF8_ENCODING for issue in collector.issues)


# =============================================================================
# 壊れたフィード（要件12）
# =============================================================================
def test_broken_feed_is_importable(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    """**壊れたフィードでも取り込めること。**

    ERROR があっても読み取り専用で内容を確認できる、が要件12 の要求である。
    例外で全体が失敗してはいけない。
    """
    result, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert result.row_counts["stops"] == 4  # 重複 1 件を除いた
    assert result.row_counts["trips"] == 3
    assert collector.has_errors()


def test_duplicate_id_is_reported_and_first_wins(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert any(issue.code == Code.DUPLICATE_ID for issue in collector.issues)

    # 最初の行が残る
    name = scalar(
        db_session,
        "SELECT stop_name FROM stops WHERE dataset_id = :ds AND stop_id = 'S1'",
        ds=dataset.id,
    )
    assert name == "あ駅"


def test_unresolved_reference_is_kept_as_raw(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**参照が壊れた行も保持される**（設計書 D-1 原則2）。"""
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    row = db_session.execute(
        text("SELECT route_pk, raw_route_id FROM trips WHERE dataset_id = :ds AND trip_id = 'T2'"),
        {"ds": dataset.id},
    ).one()

    assert row[0] is None
    assert row[1] == "R_MISSING"

    codes = {issue.code for issue in collector.issues}
    assert Code.UNRESOLVED_ROUTE_ID in codes
    assert Code.UNRESOLVED_SERVICE_ID in codes


def test_invalid_latitude_is_reported_and_nulled(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert any(issue.code == Code.INVALID_LATITUDE for issue in collector.issues)

    latitude = scalar(
        db_session,
        "SELECT stop_lat FROM stops WHERE dataset_id = :ds AND stop_id = 'S2'",
        ds=dataset.id,
    )
    assert latitude is None


def test_invalid_time_is_reported(db_session: Session, dataset: Dataset, tmp_path: Path) -> None:
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert any(issue.code == Code.INVALID_TIME for issue in collector.issues)


def test_duplicate_stop_sequence_is_reported(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert any(issue.code == Code.DUPLICATE_STOP_SEQUENCE for issue in collector.issues)


def test_unresolved_parent_station_is_reported(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    _, collector = import_feed(db_session, dataset, "mini_feed_broken", tmp_path)

    assert any(issue.code == Code.UNRESOLVED_PARENT_STATION for issue in collector.issues)
    raw = scalar(
        db_session,
        "SELECT raw_parent_station FROM stops WHERE dataset_id = :ds AND stop_id = 'S4'",
        ds=dataset.id,
    )
    assert raw == "S_NOTEXIST"


def test_import_is_idempotent_when_replacing(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """再取り込みで行が二重にならないこと。"""
    from app.services.import_service import clear_gtfs_data

    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)
    first = scalar(db_session, "SELECT count(*) FROM stops WHERE dataset_id = :ds", ds=dataset.id)

    clear_gtfs_data(db_session, dataset.id)
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)
    second = scalar(db_session, "SELECT count(*) FROM stops WHERE dataset_id = :ds", ds=dataset.id)

    assert first == second == 4


def test_simplified_shape_geometry_is_generated(
    db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """広域表示用の簡略化ジオメトリを作る（設計書 D-8 / C-4）。

    生成していないと `geo/shapes?simplified=true` が実質無効になり、
    数千点の Shape をそのまま地図へ流してしまう。
    """
    import_feed(db_session, dataset, "mini_feed_jp4", tmp_path)

    row = db_session.execute(
        text(
            "SELECT ST_NumPoints(geom), ST_NumPoints(geom_simplified), "
            "       ST_GeometryType(geom_simplified) "
            "FROM shapes WHERE dataset_id = :ds"
        ),
        {"ds": dataset.id},
    ).one()

    full, simplified, geometry_type = row
    assert simplified is not None, "geom_simplified が生成されていない"
    assert geometry_type == "ST_LineString"
    # 簡略化なので点数は増えない（2 点は下限として保たれる）
    assert 2 <= simplified <= full
