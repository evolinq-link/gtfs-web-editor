"""GTFS-JP 旧版の拡張ファイル（Tier C / 設計書 D-14）。

第4.0版では `agency_jp.txt` / `office_jp.txt` / `pattern_jp.txt` は本体仕様から
外れ「参考（第3版の仕様）」に移り、`routes_jp.txt` は第3版で `pattern_jp.txt` へ
統合されて消滅した。

**それでも Import は必ず対応する。** 手元のデータが旧版である可能性が高く、
「今後作成する必要はない」ことは「読めなくてよい」ことを意味しない（要件51-4）。

第4.0版で Export する際はこれらを出力しないが、**行は DB に残り続ける。**
`export_target_spec` を変えれば再度出力できる（設計書 G-3）。版の選択が
非可逆にならないようにするためである。
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Date,
    ForeignKey,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.gtfs.base import GtfsBase
from app.models.mixins import TimestampMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.gtfs.core import Agency, Route


class JpAgencyInfo(Base, TimestampMixin, VersionMixin):
    """agency_jp.txt（初版〜第3版）。agency と 1:0..1。

    `agency_pk` を主キーにして 1 対 1 を強制する。親が決まっているので
    ID を採番する余地がない。
    """

    __tablename__ = "jp_agency_info"

    agency_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("agency.pk", ondelete="CASCADE"), primary_key=True
    )
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # 例「○○自動車株式会社」
    agency_official_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ハイフンなしの半角数字 7 桁
    agency_zip_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 都道府県から住居表示通りに全角で
    agency_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_president_pos: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_president_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    agency: Mapped[Agency] = relationship(back_populates="jp_info")


class JpOffice(GtfsBase):
    """office_jp.txt（初版〜第3版）。営業所情報。

    バス事業者は営業所を設けて車両と乗務員を配置し、各便はいずれかの営業所が
    担当する。ダイヤ編成システムやバスロケーションシステムで管理単位として
    使われていることがある。

    第4.0版では「attributions.txt で表現できるようになった」とされているが、
    **自動移行はしない。** 営業所名を attribution の organization へ流し込むのは
    意味の変換であり、元に戻せなくなる（要件51-4）。
    """

    __tablename__ = "jp_offices"

    office_id: Mapped[str] = mapped_column(Text, nullable=False)
    office_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    office_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    office_phone: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("dataset_id", "office_id", name="uq_jp_offices_dataset_id_office_id"),
    )


class JpPattern(GtfsBase):
    """pattern_jp.txt（第3版）。停車パターン情報。

    第4.0版で **ファイルは廃止されたが `jp_pattern_id` は trips.txt の
    フィールドとして本体仕様に残った**（バスロケーションシステムで使われて
    いるため）。したがってマスタ行が存在しないのが第4.0版での正常な状態である。

    `origin_stop` / `via_stop` / `destination_stop` は**停留所名の文字列**であり
    `stop_id` ではない（仕様上「起点名」「経過地名」「終点名」）。
    stops への FK は張らない。
    """

    __tablename__ = "jp_patterns"

    jp_pattern_id: Mapped[str] = mapped_column(Text, nullable=False)
    route_update_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    origin_stop: Mapped[str | None] = mapped_column(Text, nullable=True)
    via_stop: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_stop: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "dataset_id", "jp_pattern_id", name="uq_jp_patterns_dataset_id_jp_pattern_id"
        ),
    )


class JpRouteInfo(Base, TimestampMixin, VersionMixin):
    """routes_jp.txt（初版〜第2版）。route と 1:0..1。

    第3版で pattern_jp.txt へ統合され消滅したファイル。第2版のデータを
    取り込むために保持する。
    """

    __tablename__ = "jp_route_info"

    route_pk: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("routes.pk", ondelete="CASCADE"), primary_key=True
    )
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )

    route_update_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    origin_stop: Mapped[str | None] = mapped_column(Text, nullable=True)
    via_stop: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_stop: Mapped[str | None] = mapped_column(Text, nullable=True)

    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    route: Mapped[Route] = relationship(back_populates="jp_info")
