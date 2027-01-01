"""GTFS Static の Tier A 残りと Tier B（設計書 D-12）。

feed_info / frequencies / transfers / fare_* / translations / attributions
/ pathways / levels。

GTFS-JP では `fare_attributes.txt` が必須、`fare_rules.txt` が条件付必須、
`translations.txt` が必須である（国際標準では 3 つとも任意）。
DB 上は NULL 許容にし、必須性は Validation プロファイルで判定する。
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.gtfs.base import GtfsBase

if TYPE_CHECKING:
    from app.models.gtfs.core import Trip


# =============================================================================
class License(GtfsBase):
    __tablename__ = "licenses"

    licensed_table_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_spdx_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_license_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "licensed_table_name",
            name="uq_licenses_dataset_table",
            postgresql_nulls_not_distinct=True,
        ),
    )


class FeedInfo(GtfsBase):
    __tablename__ = "feed_info"

    feed_publisher_name: Mapped[str] = mapped_column(Text, nullable=False)
    feed_publisher_url: Mapped[str] = mapped_column(Text, nullable=False)
    feed_lang: Mapped[str] = mapped_column(Text, nullable=False)
    # GTFS-JP では不要。値があれば INFO を出すが破棄しない。
    default_lang: Mapped[str | None] = mapped_column(Text, nullable=True)
    feed_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    feed_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    feed_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    feed_contact_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    feed_contact_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 通常 1 行だが、複数行のフィードも存在する。UNIQUE は張らず
    # Validation で WARNING とする（設計書 D-11）。
    __table_args__ = ()


# =============================================================================
class Frequency(GtfsBase):
    __tablename__ = "frequencies"

    trip_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("trips.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_trip_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 時刻は秒に正規化（24 時間超を扱うため）
    start_time: Mapped[int] = mapped_column(Integer, nullable=False)
    end_time: Mapped[int] = mapped_column(Integer, nullable=False)
    headway_secs: Mapped[int] = mapped_column(Integer, nullable=False)
    exact_times: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    trip: Mapped[Trip | None] = relationship()

    __table_args__ = (
        UniqueConstraint("trip_pk", "start_time", name="uq_frequencies_trip_pk_start_time"),
        CheckConstraint("headway_secs > 0", name="headway_positive"),
        CheckConstraint("start_time >= 0", name="start_time_non_negative"),
        CheckConstraint("end_time >= start_time", name="period_ordered"),
        CheckConstraint("exact_times IS NULL OR exact_times IN (0, 1)", name="exact_times_valid"),
        Index("ix_frequencies_trip_pk", "trip_pk"),
    )


# =============================================================================
class Transfer(GtfsBase):
    """transfers.txt。

    from / to のすべてが任意 FK なので UNIQUE を張れない。重複は Validation で
    検出する（設計書 D-12）。
    """

    __tablename__ = "transfers"

    from_stop_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    to_stop_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    from_route_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="RESTRICT"), nullable=True
    )
    to_route_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="RESTRICT"), nullable=True
    )
    from_trip_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("trips.pk", ondelete="RESTRICT"), nullable=True
    )
    to_trip_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("trips.pk", ondelete="RESTRICT"), nullable=True
    )

    raw_from_stop_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_to_stop_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_from_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_to_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_from_trip_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_to_trip_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    transfer_type: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    min_transfer_time: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        CheckConstraint("transfer_type BETWEEN 0 AND 5", name="transfer_type_valid"),
        CheckConstraint(
            "min_transfer_time IS NULL OR min_transfer_time >= 0", name="min_transfer_time_valid"
        ),
        Index("ix_transfers_from_stop_pk", "from_stop_pk"),
        Index("ix_transfers_to_stop_pk", "to_stop_pk"),
    )


# =============================================================================
class FareAttribute(GtfsBase):
    """fare_attributes.txt。**GTFS-JP では必須**（国際標準では任意）。"""

    __tablename__ = "fare_attributes"

    fare_id: Mapped[str] = mapped_column(Text, nullable=False)
    # 丸め誤差を避けて NUMERIC。運賃は金額なので float にしない。
    price: Mapped[Any] = mapped_column(Numeric(12, 4), nullable=False)
    currency_type: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_method: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # NULL は「乗換回数無制限」を意味する。0 と区別する必要がある。
    transfers: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    agency_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agency.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_agency_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    transfer_duration: Mapped[int | None] = mapped_column(Integer, nullable=True)

    rules: Mapped[list[FareRule]] = relationship(
        back_populates="fare", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("dataset_id", "fare_id", name="uq_fare_attributes_dataset_id_fare_id"),
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("payment_method IN (0, 1)", name="payment_method_valid"),
        CheckConstraint("transfers IS NULL OR transfers BETWEEN 0 AND 2", name="transfers_valid"),
    )


class FareRule(GtfsBase):
    """fare_rules.txt。**GTFS-JP では条件付必須**（均一運賃以外は必須）。"""

    __tablename__ = "fare_rules"

    fare_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("fare_attributes.pk", ondelete="CASCADE"), nullable=True
    )
    raw_fare_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    route_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 運賃ゾーンは実体テーブルが無いので TEXT のまま（stops.zone_id と対応）
    origin_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    contains_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    fare: Mapped[FareAttribute | None] = relationship(back_populates="rules")

    __table_args__ = (
        Index("ix_fare_rules_fare_pk", "fare_pk"),
        Index("ix_fare_rules_route_pk", "route_pk"),
    )


# =============================================================================
class Translation(GtfsBase):
    """translations.txt。**GTFS-JP では必須**（設計書 D-12 / A-5-4）。

    **内部 FK に解決しない。** `table_name` + `record_id` は GTFS 側の汎用参照で、
    参照先テーブルが実行時に決まる。ポリモーフィック FK を張ると Migration も
    削除連鎖も破綻する。代わりに Index を 2 本張り、参照の妥当性は Validation で
    検査する。

    仕様は 2 つの指定方式を認めており、両方に対応する（A-5-4）。
    同一対象に両方あれば `record_id` 方式が優先される。
    """

    __tablename__ = "translations"

    table_name: Mapped[str] = mapped_column(String(64), nullable=False)
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    # 読み仮名は "ja-Hrkt"、英訳は "en"
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    translation: Mapped[str] = mapped_column(Text, nullable=False)

    record_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # stop_times の stop_sequence のみで使う
    record_sub_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    field_value: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # 仕様通りの排他（record_id 方式と field_value 方式は同時に使えない）
        CheckConstraint(
            "(record_id IS NOT NULL) <> (field_value IS NOT NULL)",
            name="record_id_xor_field_value",
        ),
        UniqueConstraint(
            "dataset_id",
            "table_name",
            "field_name",
            "language",
            "record_id",
            "record_sub_id",
            "field_value",
            name="uq_translations_target",
            postgresql_nulls_not_distinct=True,
        ),
        # record_id 方式の引き
        Index(
            "ix_translations_record_lookup",
            "dataset_id",
            "table_name",
            "record_id",
            "field_name",
            "language",
        ),
        # field_value 方式の引き。**field_value を language より前に置く**（0026）。
        # 一覧に読み仮名を添えるときは言語を指定せずに値で引くため、language が
        # 先にあると値で絞れず、Dataset 内の訳語を全件たどっていた
        Index(
            "ix_translations_value_lookup",
            "dataset_id",
            "table_name",
            "field_name",
            "field_value",
            "language",
        ),
    )


# =============================================================================
class Attribution(GtfsBase):
    """attributions.txt。GTFS-JP では推奨、3 つの `is_*` は条件付必須。"""

    __tablename__ = "attributions"

    attribution_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    agency_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agency.pk", ondelete="RESTRICT"), nullable=True
    )
    route_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="RESTRICT"), nullable=True
    )
    trip_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("trips.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_agency_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_route_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_trip_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    organization_name: Mapped[str] = mapped_column(Text, nullable=False)
    is_producer: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    is_operator: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    is_authority: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    attribution_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    attribution_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    attribution_phone: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # 少なくとも 1 つの役割が立っている必要がある（GTFS 仕様）
        CheckConstraint(
            "coalesce(is_producer, 0) = 1 OR coalesce(is_operator, 0) = 1 "
            "OR coalesce(is_authority, 0) = 1",
            name="at_least_one_role",
        ),
        UniqueConstraint(
            "dataset_id",
            "attribution_id",
            name="uq_attributions_dataset_id_attribution_id",
            postgresql_nulls_not_distinct=False,
        ),
    )


# =============================================================================
class Level(GtfsBase):
    """levels.txt（Tier B）。pathways にエレベーターがあれば必須。"""

    __tablename__ = "levels"

    level_id: Mapped[str] = mapped_column(Text, nullable=False)
    level_index: Mapped[float] = mapped_column(Double, nullable=False)
    level_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("dataset_id", "level_id", name="uq_levels_dataset_id_level_id"),
    )


class Pathway(GtfsBase):
    """pathways.txt（Tier B）。

    GTFS-JP では「データ作成者が自ら管理する経路について作成する」前提であり、
    駅構内の全経路を網羅する必要はない。
    """

    __tablename__ = "pathways"

    pathway_id: Mapped[str] = mapped_column(Text, nullable=False)

    from_stop_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    to_stop_pk: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stops.pk", ondelete="RESTRICT"), nullable=True
    )
    raw_from_stop_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_to_stop_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    pathway_mode: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_bidirectional: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    length: Mapped[float | None] = mapped_column(Double, nullable=True)
    traversal_time: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stair_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_slope: Mapped[float | None] = mapped_column(Double, nullable=True)
    min_width: Mapped[float | None] = mapped_column(Double, nullable=True)
    signposted_as: Mapped[str | None] = mapped_column(Text, nullable=True)
    reversed_signposted_as: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("dataset_id", "pathway_id", name="uq_pathways_dataset_id_pathway_id"),
        CheckConstraint("pathway_mode BETWEEN 1 AND 7", name="pathway_mode_valid"),
        CheckConstraint("is_bidirectional IN (0, 1)", name="is_bidirectional_valid"),
        CheckConstraint("length IS NULL OR length >= 0", name="length_non_negative"),
        CheckConstraint(
            "traversal_time IS NULL OR traversal_time >= 0", name="traversal_time_non_negative"
        ),
        Index("ix_pathways_from_stop_pk", "from_stop_pk"),
        Index("ix_pathways_to_stop_pk", "to_stop_pk"),
    )
