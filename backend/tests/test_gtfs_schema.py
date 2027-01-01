"""GTFS スキーマの制約を実 DB で検証する。

設計書 D で「DB に担保させる」と決めた性質を、実際に DB が拒否することで
確認する。ここが緩いと、要件16（黙って関連データを削除しない）や
要件7（Dataset 内での ID 一意性）がアプリ側の気配り任せになる。
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Agency,
    Calendar,
    Dataset,
    Route,
    Service,
    Shape,
    ShapePoint,
    Stop,
    StopTime,
    Trip,
)
from tests.conftest import requires_db
from tests.factories import make_project

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="スキーマ検証")
    db_session.add(project)
    db_session.flush()

    ds = Dataset(project_id=project.id, name="d1", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()
    return ds


def _stop(dataset: Dataset, stop_id: str, lat: float = 35.0, lon: float = 139.0) -> Stop:
    return Stop(
        dataset_id=dataset.id, stop_id=stop_id, stop_name=stop_id, stop_lat=lat, stop_lon=lon
    )


# -----------------------------------------------------------------------------
# 主キーと ID の一意性（要件7）
# -----------------------------------------------------------------------------
def test_pk_is_generated_always_identity(db_session: Session, dataset: Dataset) -> None:
    """`GENERATED ALWAYS AS IDENTITY` なので pk を明示指定できない。

    SERIAL に戻ると明示指定が通ってしまい、Import で pk を汚染しうる。
    """
    # `session.execute()` は即時に SQL を投げるため、例外はここで出る
    # （flush() を待たない）。
    with pytest.raises(Exception, match=r"(?i)identity|GENERATED"):
        db_session.execute(
            text(
                "INSERT INTO stops "
                "(pk, dataset_id, stop_id, location_type, extra_fields, version) "
                "VALUES (999999, :ds, 'X', 0, '{}', 1)"
            ),
            {"ds": dataset.id},
        )
    db_session.rollback()


def test_stop_id_unique_within_dataset(db_session: Session, dataset: Dataset) -> None:
    db_session.add(_stop(dataset, "S1"))
    db_session.flush()
    db_session.add(_stop(dataset, "S1"))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_same_stop_id_allowed_in_other_dataset(db_session: Session, dataset: Dataset) -> None:
    """Dataset 単位で完全に分離されること（要件5）。"""
    other = Dataset(project_id=dataset.project_id, name="d2", source_type="upload", status="ready")
    db_session.add(other)
    db_session.flush()

    db_session.add(_stop(dataset, "S1"))
    db_session.add(_stop(other, "S1"))
    db_session.flush()  # 例外にならない


def test_agency_id_nulls_not_distinct(db_session: Session, dataset: Dataset) -> None:
    """agency_id 省略行は Dataset 内に 1 行しか置けない（設計書 D-4）。

    省略が許されるのは事業者が 1 件のときだけなので、これは仕様に沿う。
    """
    for _ in range(2):
        db_session.add(
            Agency(
                dataset_id=dataset.id,
                agency_id=None,
                agency_name="A",
                agency_url="http://x",
                agency_timezone="Asia/Tokyo",
            )
        )

    with pytest.raises(IntegrityError):
        db_session.flush()


# -----------------------------------------------------------------------------
# 参照整合性（要件16）
# -----------------------------------------------------------------------------
def test_route_deletion_is_blocked_while_referenced(db_session: Session, dataset: Dataset) -> None:
    """**`ON DELETE RESTRICT` を DB が守ること。**

    Route を消そうとすると DB が拒否する。黙って CASCADE しない設計を
    アプリの気配りではなく構造で担保している（設計書 D-9）。
    """
    agency = Agency(
        dataset_id=dataset.id,
        agency_id="A1",
        agency_name="A",
        agency_url="http://x",
        agency_timezone="Asia/Tokyo",
    )
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    db_session.add_all([agency, service])
    db_session.flush()

    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3, agency_pk=agency.pk)
    db_session.add(route)
    db_session.flush()

    db_session.add(
        Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    )
    db_session.flush()

    with pytest.raises(IntegrityError):
        db_session.execute(text("DELETE FROM routes WHERE pk = :pk"), {"pk": route.pk})
    db_session.rollback()


def test_stop_deletion_is_blocked_by_stop_times(db_session: Session, dataset: Dataset) -> None:
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    stop = _stop(dataset, "S1")
    db_session.add_all([service, stop])
    db_session.flush()

    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    db_session.add(route)
    db_session.flush()
    trip = Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    db_session.add(trip)
    db_session.flush()

    db_session.add(StopTime(trip_pk=trip.pk, stop_sequence=1, stop_pk=stop.pk, arrival_time=25200))
    db_session.flush()

    with pytest.raises(IntegrityError):
        db_session.execute(text("DELETE FROM stops WHERE pk = :pk"), {"pk": stop.pk})
    db_session.rollback()


def test_trip_deletion_cascades_to_stop_times(db_session: Session, dataset: Dataset) -> None:
    """stop_times は Trip の従属物なので CASCADE。

    Trip を消して stop_times が残ると、親のない発着時刻が孤立する。
    """
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    stop = _stop(dataset, "S1")
    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    db_session.add_all([service, stop, route])
    db_session.flush()

    trip = Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    db_session.add(trip)
    db_session.flush()
    db_session.add(StopTime(trip_pk=trip.pk, stop_sequence=1, stop_pk=stop.pk))
    db_session.flush()

    db_session.execute(text("DELETE FROM trips WHERE pk = :pk"), {"pk": trip.pk})
    db_session.flush()

    remaining = db_session.scalar(
        text("SELECT count(*) FROM stop_times WHERE trip_pk = :pk"), {"pk": trip.pk}
    )
    assert remaining == 0


def test_dataset_deletion_cascades_to_gtfs_tables(db_session: Session, dataset: Dataset) -> None:
    db_session.add(_stop(dataset, "S1"))
    db_session.flush()

    db_session.execute(text("DELETE FROM datasets WHERE id = :id"), {"id": dataset.id})
    db_session.flush()

    remaining = db_session.scalar(
        text("SELECT count(*) FROM stops WHERE dataset_id = :id"), {"id": dataset.id}
    )
    assert remaining == 0


# -----------------------------------------------------------------------------
# 生成列とジオメトリ（設計書 D-5）
# -----------------------------------------------------------------------------
def test_stop_geom_is_generated_from_lat_lon(db_session: Session, dataset: Dataset) -> None:
    """**緯度経度から幾何が自動生成されること。**

    アプリ側に同期漏れの余地が無いのが要点である。
    """
    stop = _stop(dataset, "S1", lat=35.6812, lon=139.7671)
    db_session.add(stop)
    db_session.flush()

    wkt = db_session.scalar(
        text("SELECT ST_AsText(geom) FROM stops WHERE pk = :pk"), {"pk": stop.pk}
    )
    assert wkt == "POINT(139.7671 35.6812)"


def test_stop_geom_follows_lat_lon_update(db_session: Session, dataset: Dataset) -> None:
    stop = _stop(dataset, "S1", lat=35.0, lon=139.0)
    db_session.add(stop)
    db_session.flush()

    stop.stop_lat = 36.5
    stop.stop_lon = 140.5
    db_session.flush()

    wkt = db_session.scalar(
        text("SELECT ST_AsText(geom) FROM stops WHERE pk = :pk"), {"pk": stop.pk}
    )
    assert wkt == "POINT(140.5 36.5)"


def test_stop_geom_is_null_without_coordinates(db_session: Session, dataset: Dataset) -> None:
    """座標が無い停留所は geom も NULL。

    地図に出せない停留所は「存在しない」ではなく「座標未設定」として
    扱う必要がある（UI 設計 7章）。
    """
    stop = Stop(dataset_id=dataset.id, stop_id="S_nogeo", stop_name="座標なし")
    db_session.add(stop)
    db_session.flush()

    geom = db_session.scalar(text("SELECT geom FROM stops WHERE pk = :pk"), {"pk": stop.pk})
    assert geom is None


def test_geom_cannot_be_written_directly(db_session: Session, dataset: Dataset) -> None:
    """生成列なので直接 UPDATE できない。"""
    stop = _stop(dataset, "S1")
    db_session.add(stop)
    db_session.flush()

    with pytest.raises(Exception, match=r"(?i)generated|cannot"):
        db_session.execute(
            text("UPDATE stops SET geom = ST_SetSRID(ST_MakePoint(0, 0), 4326) WHERE pk = :pk"),
            {"pk": stop.pk},
        )
    db_session.rollback()


# -----------------------------------------------------------------------------
# GTFS 時刻（設計書 D-1 原則3）
# -----------------------------------------------------------------------------
def test_time_over_24h_is_storable(db_session: Session, dataset: Dataset) -> None:
    """**24 時間超の時刻を保持できること。**

    TIME 型なら 25:30:00 を保存できない。秒の整数にしている理由がこれである。
    """
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    stop = _stop(dataset, "S1")
    db_session.add_all([service, route, stop])
    db_session.flush()

    trip = Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    db_session.add(trip)
    db_session.flush()

    # 25:30:00 = 91800 秒
    db_session.add(
        StopTime(
            trip_pk=trip.pk,
            stop_sequence=1,
            stop_pk=stop.pk,
            arrival_time=91800,
            departure_time=91800,
        )
    )
    db_session.flush()

    stored = db_session.scalar(
        text("SELECT arrival_time FROM stop_times WHERE trip_pk = :pk"), {"pk": trip.pk}
    )
    assert stored == 91800


def test_negative_time_is_rejected(db_session: Session, dataset: Dataset) -> None:
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    db_session.add_all([service, route])
    db_session.flush()
    trip = Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    db_session.add(trip)
    db_session.flush()

    db_session.add(StopTime(trip_pk=trip.pk, stop_sequence=1, arrival_time=-60))
    with pytest.raises(IntegrityError):
        db_session.flush()


# -----------------------------------------------------------------------------
# 順序の一意性（要件12）
# -----------------------------------------------------------------------------
def test_stop_sequence_unique_within_trip(db_session: Session, dataset: Dataset) -> None:
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    db_session.add_all([service, route])
    db_session.flush()
    trip = Trip(dataset_id=dataset.id, trip_id="T1", route_pk=route.pk, service_pk=service.pk)
    db_session.add(trip)
    db_session.flush()

    db_session.add(StopTime(trip_pk=trip.pk, stop_sequence=1))
    db_session.flush()
    db_session.add(StopTime(trip_pk=trip.pk, stop_sequence=1))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_shape_pt_sequence_unique_within_shape(db_session: Session, dataset: Dataset) -> None:
    shape = Shape(dataset_id=dataset.id, shape_id="SHP1")
    db_session.add(shape)
    db_session.flush()

    db_session.add(
        ShapePoint(shape_pk=shape.pk, shape_pt_sequence=1, shape_pt_lat=35.0, shape_pt_lon=139.0)
    )
    db_session.flush()
    db_session.add(
        ShapePoint(shape_pk=shape.pk, shape_pt_sequence=1, shape_pt_lat=35.1, shape_pt_lon=139.1)
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


# -----------------------------------------------------------------------------
# 値域（要件12: 無効な緯度・経度・日付）
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(("lat", "lon"), [(91.0, 139.0), (-91.0, 139.0), (35.0, 181.0)])
def test_out_of_range_coordinates_are_rejected(
    db_session: Session, dataset: Dataset, lat: float, lon: float
) -> None:
    db_session.add(_stop(dataset, "S_bad", lat=lat, lon=lon))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_calendar_period_must_be_ordered(db_session: Session, dataset: Dataset) -> None:
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    db_session.add(service)
    db_session.flush()

    db_session.add(
        Calendar(
            service_pk=service.pk,
            dataset_id=dataset.id,
            monday=1,
            tuesday=1,
            wednesday=1,
            thursday=1,
            friday=1,
            saturday=0,
            sunday=0,
            start_date=date(2026, 9, 30),
            end_date=date(2026, 4, 1),  # 逆順
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_calendar_weekday_must_be_zero_or_one(db_session: Session, dataset: Dataset) -> None:
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    db_session.add(service)
    db_session.flush()

    db_session.add(
        Calendar(
            service_pk=service.pk,
            dataset_id=dataset.id,
            monday=2,
            tuesday=1,
            wednesday=1,
            thursday=1,
            friday=1,
            saturday=0,
            sunday=0,
            start_date=date(2026, 4, 1),
            end_date=date(2026, 9, 30),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_route_color_must_be_hex(db_session: Session, dataset: Dataset) -> None:
    db_session.add(Route(dataset_id=dataset.id, route_id="R1", route_type=3, route_color="ZZZZZZ"))
    with pytest.raises(IntegrityError):
        db_session.flush()


# -----------------------------------------------------------------------------
# GTFS-JP 拡張（設計書 A-5-2 / D-9）
# -----------------------------------------------------------------------------
def test_jp_pattern_id_works_without_master_row(db_session: Session, dataset: Dataset) -> None:
    """**マスタ行が無くても jp_pattern_id を持てること。**

    第4.0版では pattern_jp.txt が廃止され ID だけが残る。FK を正にすると
    第4.0版のデータを取り込めなくなる（設計書 D-9）。
    """
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    route = Route(dataset_id=dataset.id, route_id="R1", route_type=3)
    db_session.add_all([service, route])
    db_session.flush()

    trip = Trip(
        dataset_id=dataset.id,
        trip_id="T1",
        route_pk=route.pk,
        service_pk=service.pk,
        jp_pattern_id="8",
        jp_pattern_pk=None,
        jp_trip_desc="学校休業日には運休します。",
        jp_trip_desc_symbol="▲",
    )
    db_session.add(trip)
    db_session.flush()

    assert trip.jp_pattern_id == "8"
    assert trip.jp_pattern_pk is None


def test_jp_parent_route_id_is_free_text(db_session: Session, dataset: Dataset) -> None:
    """jp_parent_route_id に FK を張っていないこと。

    親 route の実体テーブルが無く、版によって意味が異なるため。
    """
    route = Route(
        dataset_id=dataset.id, route_id="R1", route_type=3, jp_parent_route_id="存在しない親"
    )
    db_session.add(route)
    db_session.flush()  # 例外にならない

    assert route.jp_parent_route_id == "存在しない親"


# -----------------------------------------------------------------------------
# 未解決参照（設計書 D-1 原則2）
# -----------------------------------------------------------------------------
def test_unresolved_reference_can_be_stored(db_session: Session, dataset: Dataset) -> None:
    """**参照が壊れた行も保持できること。**

    ERROR があっても読み取り専用で内容を確認できる（要件12）ための前提。
    FK は NULL、`raw_*_id` に元の文字列が残る。
    """
    service = Service(dataset_id=dataset.id, service_id="平日", source="calendar")
    db_session.add(service)
    db_session.flush()

    trip = Trip(
        dataset_id=dataset.id,
        trip_id="T_broken",
        route_pk=None,
        raw_route_id="R_NOTEXIST",
        service_pk=service.pk,
    )
    db_session.add(trip)
    db_session.flush()

    assert trip.route_pk is None
    assert trip.raw_route_id == "R_NOTEXIST"


# -----------------------------------------------------------------------------
# 楽観的ロック（要件34）
# -----------------------------------------------------------------------------
def test_version_increments_on_update(db_session: Session, dataset: Dataset) -> None:
    stop = _stop(dataset, "S1")
    db_session.add(stop)
    db_session.flush()
    assert stop.version == 1

    stop.stop_name = "変更後"
    db_session.flush()

    assert stop.version == 2


def test_stop_times_has_no_version_column(db_session: Session) -> None:
    """stop_times は version を持たない（設計書 D-10）。

    楽観ロックは親 Trip の version で取る。数百万行に版数列を持たせない。
    """
    columns = db_session.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = 'stop_times'")
    ).scalars()
    names = set(columns)

    assert "version" not in names
    assert "dataset_id" not in names
    assert "created_by" not in names


def test_shape_points_is_minimal(db_session: Session) -> None:
    columns = db_session.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = 'shape_points'")
    ).scalars()
    names = set(columns)

    assert "dataset_id" not in names
    assert "version" not in names
    assert names == {
        "pk",
        "shape_pk",
        "shape_pt_sequence",
        "shape_pt_lat",
        "shape_pt_lon",
        "shape_dist_traveled",
        "extra_fields",
    }


# -----------------------------------------------------------------------------
# 監査ログの保護（設計書 E-7）
# -----------------------------------------------------------------------------
def test_audit_log_survives_dataset_deletion(db_session: Session, dataset: Dataset) -> None:
    """**Dataset 削除の記録が Dataset 削除で消えないこと。**

    CASCADE ではなく SET NULL にしている理由がこれである。
    """
    db_session.execute(
        text(
            "INSERT INTO audit_logs (dataset_id, action, dataset_name_snapshot, summary) "
            "VALUES (:ds, 'DELETE', :name, 'Dataset を削除')"
        ),
        {"ds": dataset.id, "name": dataset.name},
    )
    db_session.flush()

    db_session.execute(text("DELETE FROM datasets WHERE id = :id"), {"id": dataset.id})
    db_session.flush()

    row = db_session.execute(
        text(
            "SELECT dataset_id, dataset_name_snapshot FROM audit_logs "
            "WHERE action = 'DELETE' ORDER BY id DESC LIMIT 1"
        )
    ).one()

    assert row.dataset_id is None
    assert row.dataset_name_snapshot == "d1"


# -----------------------------------------------------------------------------
# translations（設計書 D-12）
# -----------------------------------------------------------------------------
def test_translation_requires_exactly_one_target_method(
    db_session: Session, dataset: Dataset
) -> None:
    """record_id 方式と field_value 方式は排他（GTFS 仕様）。"""
    with pytest.raises(IntegrityError, match="record_id_xor_field_value"):
        db_session.execute(
            text(
                "INSERT INTO translations "
                "(dataset_id, table_name, field_name, language, translation, "
                " record_id, field_value, extra_fields, version) "
                "VALUES (:ds, 'stops', 'stop_name', 'ja-Hrkt', 'しやくしょまえ', "
                "'23_1', '市役所前', '{}', 1)"
            ),
            {"ds": dataset.id},
        )
    db_session.rollback()
