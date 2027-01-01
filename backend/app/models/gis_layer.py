"""GIS分析レイヤ（Basicプラン向け / GIS分析機能の実装計画 参照）。

全国共通の参照データ（`GisFeature`）と、Project ごとの表示設定
（`ProjectGisLayer`）を分離する。前者は Project に属さず一度取り込めば
全 Project から参照できる。後者は「どの Project でどの種別をどの範囲まで
有効にするか」だけを持つ、薄い設定テーブルである。

`GisImportBatch` は取り込み履歴（トレーサビリティ）で、1 回のアップロードが
1 行になる。誤った取り込みは行削除ではなく batch 単位のやり直しにする
（`gis_features.import_batch_id` の `ondelete="CASCADE"`）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.mixins import ActorMixin, TimestampMixin

if TYPE_CHECKING:
    from app.models.user import User

# 対象データの種別。フロントの表示名・色分けは `app/security/plan_features.py`
# ではなくフロント側の定数で持つ（バックエンドは種別コードのみ扱う）。
GIS_LAYER_TYPES = (
    "population_mesh",
    "school",
    "medical_facility",
    "land_price_public",
    "land_price_prefectural",
    "elevation_slope_mesh",
    "station_ridership",
)

# インポート時の幾何タイプ検証に使う（Shapefile の実ジオメトリと突き合わせる）。
GIS_LAYER_GEOMETRY_KIND = {
    "population_mesh": "polygon",
    "school": "point",
    "medical_facility": "point",
    "land_price_public": "point",
    "land_price_prefectural": "point",
    "elevation_slope_mesh": "polygon",
    "station_ridership": "point",
}

GIS_IMPORT_BATCH_STATUSES = ("processing", "completed", "failed")
GIS_IMPORT_BATCH_SOURCES = ("upload", "api")


class GisImportBatch(Base, TimestampMixin, ActorMixin):
    """データ取り込みの履歴（1 回の取り込み = 1 行）。

    `source` で取り込み経路を区別する: `"upload"` は管理者が Shapefile(.zip)
    をアップロードしたもの、`"api"` は不動産情報ライブラリからの自動取得
    （実装計画「不動産情報ライブラリからのGISレイヤ自動取得」参照）。

    `created_at`/`created_by`（`TimestampMixin`/`ActorMixin`）がそのまま
    取り込み日時・取り込み実行者を表す。取り込み中の状態しか更新しない
    （`status`/`row_count`/`error_message`）ため `VersionMixin` は使わない。
    """

    __tablename__ = "gis_import_batches"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    layer_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # JIS X0401（都道府県コード2桁）。メッシュ系も含め、取り込み単位は常に都道府県。
    prefecture_code: Mapped[str] = mapped_column(String(2), nullable=False)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="upload", server_default=text("'upload'")
    )
    # source="upload" ではアップロードされたファイル名、source="api" では
    # 取得元データセットの識別子(例: "XKT006 z13")を入れる。
    source_filename: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="processing", server_default=text("'processing'")
    )
    row_count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    # **利用者向けの文言のみ。Stack Trace を入れない**（`Job.error_message` と同じ方針）。
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    importer: Mapped[User | None] = relationship(
        foreign_keys="GisImportBatch.created_by", viewonly=True
    )
    features: Mapped[list[GisFeature]] = relationship(
        back_populates="import_batch", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(f"layer_type IN {GIS_LAYER_TYPES}", name="layer_type_valid"),
        CheckConstraint(f"status IN {GIS_IMPORT_BATCH_STATUSES}", name="status_valid"),
        CheckConstraint(f"source IN {GIS_IMPORT_BATCH_SOURCES}", name="source_valid"),
        Index("ix_gis_import_batches_layer_prefecture", "layer_type", "prefecture_code"),
    )

    def __repr__(self) -> str:
        return (
            f"<GisImportBatch id={self.id} layer_type={self.layer_type!r} "
            f"prefecture_code={self.prefecture_code!r} status={self.status!r}>"
        )


class GisFeature(Base):
    """全国共通の参照フィーチャ（Project に属さない）。

    7 種別すべてを 1 表に持つ。種別ごとに属性の意味が大きく異なるため、
    列を正規化せず `properties`（JSONB）へそのまま詰める
    （`AuditLog.before_data`/`after_data` と同じ「属性は JSONB」方針）。
    `geom` は種別によって Point にも Polygon/MultiPolygon にもなるため、
    列自体は汎用の `GEOMETRY` にし、具体的な型検証はインポート時に
    `GIS_LAYER_GEOMETRY_KIND` と突き合わせて行う（DB 制約では強制しない）。
    """

    __tablename__ = "gis_features"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    layer_type: Mapped[str] = mapped_column(String(32), nullable=False)
    prefecture_code: Mapped[str] = mapped_column(String(2), nullable=False)
    # メッシュ系（population_mesh / elevation_slope_mesh）のみ使う。JIS X0410。
    mesh_code: Mapped[str | None] = mapped_column(String(11), nullable=True)

    geom: Mapped[Any] = mapped_column(
        Geometry(geometry_type="GEOMETRY", srid=4326, spatial_index=False), nullable=False
    )
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    import_batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("gis_import_batches.id", ondelete="CASCADE"), nullable=False
    )

    import_batch: Mapped[GisImportBatch] = relationship(back_populates="features")

    __table_args__ = (
        CheckConstraint(f"layer_type IN {GIS_LAYER_TYPES}", name="layer_type_valid"),
        Index("ix_gis_features_layer_prefecture", "layer_type", "prefecture_code"),
        Index("ix_gis_features_import_batch_id", "import_batch_id"),
        Index("ix_gis_features_geom", "geom", postgresql_using="gist"),
    )

    def __repr__(self) -> str:
        return (
            f"<GisFeature id={self.id} layer_type={self.layer_type!r} "
            f"prefecture_code={self.prefecture_code!r}>"
        )


class ProjectGisLayer(Base, TimestampMixin, ActorMixin):
    """Project 単位の GIS レイヤ表示設定（Basicプランのみ意味を持つ）。

    `gis_features` そのものを Project ごとに複製せず、「どの種別を」
    「どの都道府県まで」「（メッシュ系は）どの矩形まで」有効にするかだけを
    持つ。地図配信 API はここでの設定と地図の bbox の両方で絞り込む。
    """

    __tablename__ = "project_gis_layers"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    layer_type: Mapped[str] = mapped_column(String(32), nullable=False)

    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # 有効化する都道府県（JIS X0401 コードの配列）。点系5種はこれのみで絞り込む。
    prefecture_codes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # メッシュ系2種のみ使う任意の絞り込み矩形（{min_lon, min_lat, max_lon, max_lat}）。
    bbox: Mapped[dict[str, float] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(f"layer_type IN {GIS_LAYER_TYPES}", name="layer_type_valid"),
        UniqueConstraint("project_id", "layer_type", name="uq_project_gis_layers_project_layer"),
    )

    def __repr__(self) -> str:
        return (
            f"<ProjectGisLayer project_id={self.project_id} "
            f"layer_type={self.layer_type!r} enabled={self.enabled}>"
        )
