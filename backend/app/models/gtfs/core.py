"""GTFS Static の中核テーブル（設計書 D-4 〜 D-10）。

設計上の要点:

- **参照は内部 FK を正とし、未解決参照は `raw_*_id` に退避する**（D-1 原則2）。
  Export は FK 経由の JOIN で ID を復元するため、ID 変更時の二重管理が起きない。
  正常な Dataset では `raw_*_id` はすべて NULL になる。
- **GTFS 時刻は秒の整数で保持する**（D-1 原則3）。`25:30:00` は `91800`。
  TIME 型は 24:00:00 以降を表現できないため使わない。
- **`ON DELETE RESTRICT` で参照整合性を DB に担保させる**（要件16）。
  Route を消そうとすると DB が拒否し、Service 層が被参照を返す。
  黙って CASCADE しない設計を構造で守る。
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.gtfs.base import GtfsBase

if TYPE_CHECKING:
    from app.models.gtfs.jp import JpAgencyInfo, JpOffice, JpPattern, JpRouteInfo
    from app.models.gtfs.optional import Level

# GTFS の緯度経度の妥当範囲。CHECK で弾き、Validation でも報告する
# （FK だけに頼らず独自 Validation を実装する / 要件51-5）。
LATITUDE_RANGE = "BETWEEN -90 AND 90"
LONGITUDE_RANGE = "BETWEEN -180 AND 180"


# =============================================================================
class Agency(GtfsBase):
    __tablename__ = "agency"

    # GTFS 上は事業者が 1 件のときのみ省略可。
    agency_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_name: Mapped[str] = mapped_column(Text, nullable=False)
    agency_url: Mapped[str] = mapped_column(Text, nullable=False)
    # IANA タイムゾーン名。存在確認は Validation で行う。
    agency_timezone: Mapped[str] = mapped_column(Text, nullable=False)
    agency_lang: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_fare_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    cemv_support: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    routes: Mapped[list[Route]] = relationship(back_populates="agency")
    jp_info: Mapped[JpAgencyInfo | None] = relationship(
        back_populates="agency", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        # NULLS NOT DISTINCT（PG15+）により、agency_id 省略行が Dataset 内に
        # 2 行以上入ることを防ぐ。省略が許されるのは 1 件のときだけなので、
        # これは仕様に沿った制約である（設計書 D-4）。
        UniqueConstraint(
            "dataset_id",
            "agency_id",
            name="uq_agency_dataset_id_agency_id",
            postgresql_nulls_not_distinct=True,
        ),
    )


# =============================================================================
class Stop(GtfsBase):
    __tablename__ = "stops"

    stop_id: Mapped[str] = mapped_column(Text, nullable=False)
    stop_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    # location_type 0/1/2 では必須。条件付きなので NOT NULL にせず Validation で検査。
    stop_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # GTFS-JP では不要（読み仮名は translations.txt で表現する）。
    # 値があれば JP_UNNECESSARY_FIELD として INFO を出すが、破棄はしない。
    tts_stop_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_desc: Mapped[str | None] = mapped_column(Text, nullable=True)

    stop_lat: Mapped[float | None] = mapped_column(Double, nullable=True)
    stop_lon: Mapped[float | None] = mapped_column(Double, nullable=True)

    # **生成列にするのが要点である**（設計書 D-5）。
    # 緯度経度を編集すれば幾何が自動追従し、アプリ側に同期漏れの余地がない。
    geom: Mapped[Any | None] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False),
        Computed("ST_SetSRID(ST_MakePoint(stop_lon, stop_lat), 4326)", persisted=True),
        nullable=True,
    )

    # 運賃ゾーン。実体テーブルは無いので FK を張らない。
    zone_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_type: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )

    parent_station_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_parent_station: Mapped[str | None] = mapped_column(Text, nullable=True)

    stop_timezone: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_access: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    wheelchair_boarding: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    level_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("levels.pk", ondelete="SET NULL"), nullable=True
    )
    raw_level_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    platform_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    parent_station: Mapped[Stop | None] = relationship(remote_side="Stop.pk")
    level: Mapped[Level | None] = relationship()
    stop_times: Mapped[list[StopTime]] = relationship(back_populates="stop")

    __table_args__ = (
        UniqueConstraint("dataset_id", "stop_id", name="uq_stops_dataset_id_stop_id"),
        CheckConstraint("stop_access IN (0, 1)", name="stop_access_valid"),
        CheckConstraint(f"stop_lat IS NULL OR stop_lat {LATITUDE_RANGE}", name="lat_range"),
        CheckConstraint(f"stop_lon IS NULL OR stop_lon {LONGITUDE_RANGE}", name="lon_range"),
        CheckConstraint("location_type BETWEEN 0 AND 4", name="location_type_valid"),
        CheckConstraint(
            "wheelchair_boarding IS NULL OR wheelchair_boarding BETWEEN 0 AND 2",
            name="wheelchair_boarding_valid",
        ),
        # 地図の bbox 取得（API 設計 6-8）で使う
        Index("ix_stops_geom", "geom", postgresql_using="gist"),
        Index("ix_stops_dataset_id_stop_name", "dataset_id", "stop_name"),
        # キーワード検索。pg_trgm の GIN で部分一致を高速化する。
        Index(
            "ix_stops_stop_name_trgm",
            "stop_name",
            postgresql_using="gin",
            postgresql_ops={"stop_name": "gin_trgm_ops"},
        ),
        Index(
            "ix_stops_parent_station_pk",
            "parent_station_pk",
            postgresql_where=text("parent_station_pk IS NOT NULL"),
        ),
    )


# =============================================================================
class Route(GtfsBase):
    __tablename__ = "routes"

    route_id: Mapped[str] = mapped_column(Text, nullable=False)

    agency_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agency.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_agency_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # short / long のどちらかは必須（Validation で検査）
    route_short_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    route_long_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    route_desc: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 拡張 route_type（1xxx 等）があるため CHECK は緩く、Validation で警告する
    route_type: Mapped[int] = mapped_column(Integer, nullable=False)
    route_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    route_color: Mapped[str | None] = mapped_column(String(6), nullable=True)
    route_text_color: Mapped[str | None] = mapped_column(String(6), nullable=True)
    route_sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    continuous_pickup: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    continuous_drop_off: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # 値があると networks.txt / route_networks.txt は条件付禁止（設計書 A-5-1）
    network_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 第4.0版で追加された国際標準フィールド
    cemv_support: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    # --- GTFS-JP 拡張（設計書 A-5-2）-----------------------------------------
    # FK にしない。親 route の実体テーブルが無く、版によって意味が異なる
    # （第2版までと第3版以降で指すものが違う）。値の自動変換もしない。
    jp_parent_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    agency: Mapped[Agency | None] = relationship(back_populates="routes")
    trips: Mapped[list[Trip]] = relationship(back_populates="route")
    jp_info: Mapped[JpRouteInfo | None] = relationship(
        back_populates="route", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("dataset_id", "route_id", name="uq_routes_dataset_id_route_id"),
        CheckConstraint(
            "route_color IS NULL OR route_color ~ '^[0-9A-Fa-f]{6}$'", name="route_color_hex"
        ),
        CheckConstraint(
            "route_text_color IS NULL OR route_text_color ~ '^[0-9A-Fa-f]{6}$'",
            name="route_text_color_hex",
        ),
        CheckConstraint(
            "continuous_pickup IS NULL OR continuous_pickup BETWEEN 0 AND 3",
            name="continuous_pickup_valid",
        ),
        CheckConstraint(
            "continuous_drop_off IS NULL OR continuous_drop_off BETWEEN 0 AND 3",
            name="continuous_drop_off_valid",
        ),
        Index(
            "ix_routes_dataset_id_route_sort_order",
            "dataset_id",
            text("route_sort_order NULLS LAST"),
            "route_short_name",
        ),
        Index("ix_routes_agency_pk", "agency_pk"),
        Index(
            "ix_routes_dataset_id_jp_parent_route_id",
            "dataset_id",
            "jp_parent_route_id",
            postgresql_where=text("jp_parent_route_id IS NOT NULL"),
        ),
    )


# =============================================================================
class Service(GtfsBase):
    """service_id の受け皿（設計書 D-7）。

    **GTFS には service_id の実体を定義するファイルが無い。**
    calendar.txt にのみ現れる service、calendar_dates.txt にのみ現れる service、
    両方に現れる service がいずれも正当である。ID の受け皿を 1 枚置くことで:

      - `UNIQUE(dataset_id, service_id)`（要件7）を素直に表現できる
      - `trips.service_pk` の FK 先が単一に定まる
      - 「calendar / calendar_dates 不整合」（要件12）を 1 本のクエリで検出できる
      - Export 時にどちらのファイルへ書くかを判別できる
    """

    __tablename__ = "services"

    service_id: Mapped[str] = mapped_column(Text, nullable=False)
    # Export 判断用。Import 時に決定し、編集で更新する。
    source: Mapped[str] = mapped_column(String(16), nullable=False)

    calendar: Mapped[Calendar | None] = relationship(
        back_populates="service", cascade="all, delete-orphan", passive_deletes=True
    )
    calendar_dates: Mapped[list[CalendarDate]] = relationship(
        back_populates="service", cascade="all, delete-orphan", passive_deletes=True
    )
    trips: Mapped[list[Trip]] = relationship(back_populates="service")

    __table_args__ = (
        UniqueConstraint("dataset_id", "service_id", name="uq_services_dataset_id_service_id"),
        CheckConstraint("source IN ('calendar', 'calendar_dates', 'both')", name="source_valid"),
    )


class Calendar(Base):
    """services と 1:0..1。`service_pk` を主キーにして 1 対 1 を強制する。"""

    __tablename__ = "calendar"

    service_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.pk", ondelete="CASCADE"), primary_key=True
    )
    # 冗長だが Dataset 単位のクエリで JOIN を減らすために持つ
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )

    monday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tuesday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    wednesday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    thursday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    friday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    saturday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    sunday: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    # GTFS の YYYYMMDD は DATE 型で保持する。時刻と違い 24 時間超のような
    # 特殊性が無く、日付演算（期間算出・カレンダー UI）の恩恵が大きい。
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    service: Mapped[Service] = relationship(back_populates="calendar")

    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="period_ordered"),
        *[
            CheckConstraint(f"{day} IN (0, 1)", name=f"{day}_valid")
            for day in (
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            )
        ],
    )


class CalendarDate(Base):
    __tablename__ = "calendar_dates"

    pk: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    service_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.pk", ondelete="CASCADE"), nullable=False
    )
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )

    date: Mapped[date] = mapped_column(Date, nullable=False)
    exception_type: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    service: Mapped[Service] = relationship(back_populates="calendar_dates")

    __table_args__ = (
        UniqueConstraint("service_pk", "date", name="uq_calendar_dates_service_pk_date"),
        CheckConstraint("exception_type IN (1, 2)", name="exception_type_valid"),
        Index("ix_calendar_dates_dataset_id_date", "dataset_id", "date"),
    )


# =============================================================================
class Shape(GtfsBase):
    """shape_id の実体（設計書 D-8）。

    GTFS に shapes のヘッダファイルは無いが、`shape_id` を一意に指せる実体が
    必要である（`trips.shape_pk` の FK 先、Shape 編集の対象、キャッシュ幾何の
    置き場）。Export では shapes × shape_points を JOIN して shapes.txt を作る。
    """

    __tablename__ = "shapes"

    shape_id: Mapped[str] = mapped_column(Text, nullable=False)

    # **表示高速化用のキャッシュであり、真実は shape_points 側である。**
    # 集約（多数行 → 1 LineString）は生成列で表現できないため、
    # 編集時に geom_stale を立てて後から再生成する。
    geom: Mapped[Any | None] = mapped_column(
        Geometry("LINESTRING", srid=4326, spatial_index=False), nullable=True
    )
    # 広域表示用に簡略化したもの（ズーム別の描画で使う）
    geom_simplified: Mapped[Any | None] = mapped_column(
        Geometry("LINESTRING", srid=4326, spatial_index=False), nullable=True
    )
    # 点を編集したら true。参照時または Job で再生成して false に戻す。
    geom_stale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    point_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    total_distance_m: Mapped[float | None] = mapped_column(Double, nullable=True)

    # 元フィードの shape_dist_traveled の単位推定（設計書 H-4）。
    # 距離単位の一貫性を保って書き戻すために必要（要件23）。
    dist_unit: Mapped[str | None] = mapped_column(String(8), nullable=True)

    points: Mapped[list[ShapePoint]] = relationship(
        back_populates="shape",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ShapePoint.shape_pt_sequence",
    )
    trips: Mapped[list[Trip]] = relationship(back_populates="shape")

    __table_args__ = (
        UniqueConstraint("dataset_id", "shape_id", name="uq_shapes_dataset_id_shape_id"),
        CheckConstraint(
            "dist_unit IS NULL OR dist_unit IN ('m', 'km', 'mi', 'ft', 'unknown')",
            name="dist_unit_valid",
        ),
        Index("ix_shapes_geom", "geom", postgresql_using="gist"),
    )


class ShapePoint(Base):
    """shapes.txt の 1 行（設計書 D-8）。

    数十万〜数百万行になるため列を最小化する。`extra_fields` 以外の共通列
    （dataset_id / version / 監査 4 列）を持たない。

    - `dataset_id` を持たないのは `shape_pk` から一意に定まるため。
      Dataset 単位の削除は shapes の CASCADE で伝播する。
    - `version` を持たないのは、Shape 編集の単位が「点集合の一括置換」で
      あり、点 1 行ごとの版管理が不要だから。Audit は shapes 単位で残す。
    """

    __tablename__ = "shape_points"

    pk: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    shape_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shapes.pk", ondelete="CASCADE"), nullable=False
    )

    shape_pt_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    shape_pt_lat: Mapped[float] = mapped_column(Double, nullable=False)
    shape_pt_lon: Mapped[float] = mapped_column(Double, nullable=False)
    shape_dist_traveled: Mapped[float | None] = mapped_column(Double, nullable=True)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    shape: Mapped[Shape] = relationship(back_populates="points")

    __table_args__ = (
        # 要件7 の shape_pt_sequence 重複防止。索引としても使う。
        UniqueConstraint(
            "shape_pk", "shape_pt_sequence", name="uq_shape_points_shape_pk_shape_pt_sequence"
        ),
        CheckConstraint("shape_pt_sequence >= 0", name="sequence_non_negative"),
        CheckConstraint(f"shape_pt_lat {LATITUDE_RANGE}", name="lat_range"),
        CheckConstraint(f"shape_pt_lon {LONGITUDE_RANGE}", name="lon_range"),
        CheckConstraint(
            "shape_dist_traveled IS NULL OR shape_dist_traveled >= 0", name="dist_non_negative"
        ),
    )


# =============================================================================
class Trip(GtfsBase):
    __tablename__ = "trips"

    trip_id: Mapped[str] = mapped_column(Text, nullable=False)

    # 正常なフィードでは NOT NULL 相当だが、列定義は nullable のままにする。
    # 参照が壊れたフィードを読み込めなくしないため（設計書 D-1 原則2）。
    route_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    service_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("services.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_service_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    shape_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("shapes.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_shape_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    trip_headsign: Mapped[str | None] = mapped_column(Text, nullable=True)
    trip_short_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    direction_id: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    block_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    wheelchair_accessible: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    safe_duration_factor: Mapped[float | None] = mapped_column(Double, nullable=True)
    safe_duration_offset: Mapped[float | None] = mapped_column(Double, nullable=True)
    bikes_allowed: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # 第4.0版で追加（フェリー用途）
    cars_allowed: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    # --- GTFS-JP 拡張（設計書 A-5-2 / D-9）-----------------------------------
    # jp_pattern_id は **TEXT 列を正とする。**
    # 第4.0版では pattern_jp.txt（マスタ）が廃止され ID だけが残るため、
    # マスタ行が存在しないのが正常な状態になる。FK を正にすると
    # 第4.0版のデータを取り込めない。
    jp_pattern_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    jp_pattern_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jp_patterns.pk", ondelete="SET NULL"), nullable=True
    )
    # 運行・運休の注記（例「学校休業日には運休します。」）
    jp_trip_desc: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 時刻表記号（例「▲」）
    jp_trip_desc_symbol: Mapped[str | None] = mapped_column(Text, nullable=True)
    jp_office_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    jp_office_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jp_offices.pk", ondelete="SET NULL"), nullable=True
    )

    route: Mapped[Route | None] = relationship(back_populates="trips")
    service: Mapped[Service | None] = relationship(back_populates="trips")
    shape: Mapped[Shape | None] = relationship(back_populates="trips")
    jp_pattern: Mapped[JpPattern | None] = relationship()
    jp_office: Mapped[JpOffice | None] = relationship()
    stop_times: Mapped[list[StopTime]] = relationship(
        back_populates="trip",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="StopTime.stop_sequence",
    )

    __table_args__ = (
        UniqueConstraint("dataset_id", "trip_id", name="uq_trips_dataset_id_trip_id"),
        CheckConstraint(
            "direction_id IS NULL OR direction_id IN (0, 1)", name="direction_id_valid"
        ),
        CheckConstraint(
            "wheelchair_accessible IS NULL OR wheelchair_accessible BETWEEN 0 AND 2",
            name="wheelchair_accessible_valid",
        ),
        CheckConstraint(
            "bikes_allowed IS NULL OR bikes_allowed BETWEEN 0 AND 2", name="bikes_allowed_valid"
        ),
        CheckConstraint(
            "cars_allowed IS NULL OR cars_allowed BETWEEN 0 AND 2", name="cars_allowed_valid"
        ),
        Index("ix_trips_route_pk", "route_pk"),
        Index("ix_trips_service_pk", "service_pk"),
        Index("ix_trips_shape_pk", "shape_pk", postgresql_where=text("shape_pk IS NOT NULL")),
        Index("ix_trips_route_pk_direction_id", "route_pk", "direction_id"),
        Index(
            "ix_trips_dataset_id_block_id",
            "dataset_id",
            "block_id",
            postgresql_where=text("block_id IS NOT NULL"),
        ),
        # 停車パターンでの絞り込み（Trip が数千件になる路線で有効）
        Index(
            "ix_trips_dataset_id_jp_pattern_id",
            "dataset_id",
            "jp_pattern_id",
            postgresql_where=text("jp_pattern_id IS NOT NULL"),
        ),
    )


class StopTime(Base):
    """stop_times.txt の 1 行（設計書 D-10）。

    **本システムで最大のテーブル。** 1 Dataset で数百万行になる。
    行幅を削る判断を意図的に行っている:

    - `dataset_id` を持たない … `trip_pk` から一意。300万行で約 24MB 節約
    - `version` を持たない … 楽観ロックは**親 Trip の version** で行う。
      時刻シフトのような複数行操作を 1 版数で守れるので UX 上も正しい粒度
    - 監査 4 列を持たない … Audit は audit_logs に Trip 単位で残す

    時刻は秒の整数。`arrival_time = 91800` は `25:30:00` を意味する。
    """

    __tablename__ = "stop_times"

    pk: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    trip_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("trips.pk", ondelete="CASCADE"), nullable=False
    )

    stop_sequence: Mapped[int] = mapped_column(Integer, nullable=False)

    stop_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_stop_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 24 時間超を表現するため秒の整数（設計書 D-1 原則3）。
    # 片側だけ欠落している行はそのまま保持する（勝手に補完しない / 要件51-4）。
    arrival_time: Mapped[int | None] = mapped_column(Integer, nullable=True)
    departure_time: Mapped[int | None] = mapped_column(Integer, nullable=True)

    stop_headsign: Mapped[str | None] = mapped_column(Text, nullable=True)
    pickup_type: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    drop_off_type: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    continuous_pickup: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    continuous_drop_off: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # 初期版では自動更新しない（要件23）。明示的な再計算 API のみが書き換える。
    shape_dist_traveled: Mapped[float | None] = mapped_column(Double, nullable=True)
    timepoint: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    trip: Mapped[Trip] = relationship(back_populates="stop_times")
    stop: Mapped[Stop | None] = relationship(back_populates="stop_times")

    __table_args__ = (
        # 要件12 の stop_sequence 重複検出。索引としても使う。
        UniqueConstraint("trip_pk", "stop_sequence", name="uq_stop_times_trip_pk_stop_sequence"),
        CheckConstraint("stop_sequence >= 0", name="sequence_non_negative"),
        CheckConstraint("arrival_time IS NULL OR arrival_time >= 0", name="arrival_non_negative"),
        CheckConstraint(
            "departure_time IS NULL OR departure_time >= 0", name="departure_non_negative"
        ),
        CheckConstraint(
            "pickup_type IS NULL OR pickup_type BETWEEN 0 AND 3", name="pickup_type_valid"
        ),
        CheckConstraint(
            "drop_off_type IS NULL OR drop_off_type BETWEEN 0 AND 3", name="drop_off_type_valid"
        ),
        CheckConstraint("timepoint IS NULL OR timepoint IN (0, 1)", name="timepoint_valid"),
        CheckConstraint(
            "shape_dist_traveled IS NULL OR shape_dist_traveled >= 0", name="dist_non_negative"
        ),
        # Stop 削除時の被参照検出（要件16）と、停留所単位の時刻検索で使う。
        # **trip_pk まで持たせる**（0026）。停留所の「使用便数」での並び替えは
        # 停留所ごとに count(distinct trip_pk) を数えるため、stop_pk だけの索引だと
        # 毎回表本体を読む
        Index("ix_stop_times_stop_pk_trip_pk", "stop_pk", "trip_pk"),
    )
