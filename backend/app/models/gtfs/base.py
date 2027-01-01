"""GTFS テーブルの共通基底（設計書 D-3）。

GTFS のテーブルは 20 以上ある。同じ 8 列を毎回書くと必ずどこかで抜けるため、
抽象基底クラスにまとめる。

**`stop_times` と `shape_points` はこれを継承しない。** 行数が桁違いに多く
（数百万行）、`dataset_id` / `version` / 監査 4 列を持たせると数十 MB の
無駄になる（設計書 D-10）。両者は必要な列だけを明示的に宣言する。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Identity
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.models.base import Base
from app.models.mixins import ActorMixin, TimestampMixin, VersionMixin


class GtfsBase(Base, TimestampMixin, VersionMixin, ActorMixin):
    """Dataset に属する GTFS テーブルの基底。

    - `pk` は `GENERATED ALWAYS AS IDENTITY`（設計書 D-1 原則1）。
      GTFS の文字列 ID を主キーにしない。数百万行の JOIN コストと、
      ID 変更時の連鎖更新を避けるため。
    - `dataset_id` は `ON DELETE CASCADE`。Dataset を消せば配下は消える。
    - `extra_fields` は未知列の退避先（要件6 / 設計書 D-15）。
      Import 時に捨てないことがラウンドトリップの前提になる。
    """

    __abstract__ = True

    pk: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    @declared_attr
    @classmethod
    def dataset_id(cls) -> Mapped[int]:
        return mapped_column(
            BigInteger,
            ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )

    @declared_attr
    @classmethod
    def extra_fields(cls) -> Mapped[dict[str, Any]]:
        return mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
