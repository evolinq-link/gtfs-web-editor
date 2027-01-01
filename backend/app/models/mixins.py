"""モデル共通の列。設計書 D-3 の共通列セットに対応する。

Mixin に切り出す理由は単純で、GTFS のテーブルは M2 で 20 以上に増えるため、
同じ 6 列を毎回書くと必ずどこかで抜けるからである。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, func, text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column


class TimestampMixin:
    """作成・更新時刻。

    `updated_at` は `onupdate` で ORM 経由の更新を拾う。COPY や生 SQL の一括
    更新では発火しないため、そうした経路では明示的に設定する。
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class VersionMixin:
    """楽観的ロック用の版数（設計書 D-1 原則5 / API 設計 1-7）。

    `updated_at` の等値比較を使わないのは、timestamp の精度とタイムゾーン変換で
    誤判定しうるためである。整数の版数なら比較が曖昧にならない。

    SQLAlchemy の `version_id_col` に指定することで、UPDATE 時に
    `WHERE version = :old` が自動で付き、0 行なら StaleDataError になる。

    `server_default` も付ける。ORM を経由しない INSERT（COPY / 生 SQL / Seed）で
    NOT NULL 違反にならないようにするためで、DB 側の保証を ORM に依存させない。
    """

    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    @declared_attr.directive
    @classmethod
    def __mapper_args__(cls) -> dict[str, object]:
        return {"version_id_col": cls.version}


class ActorMixin:
    """作成者・更新者。

    Import で生成された行は NULL になる（人間の操作ではない）。
    ユーザー削除は無効化のみで行を残すため（設計書 E-1）、FK は SET NULL に
    しなくても孤児にならないが、将来の物理削除に備えて SET NULL にしておく。
    """

    @declared_attr
    @classmethod
    def created_by(cls) -> Mapped[int | None]:
        return mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    @declared_attr
    @classmethod
    def updated_by(cls) -> Mapped[int | None]:
        return mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
