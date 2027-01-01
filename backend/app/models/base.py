"""SQLAlchemy の宣言的基底。

命名規約を先に固定しておくのが要点である。既定のままだと Alembic の
autogenerate が制約名を付けずに差分を出し、ダウングレードで名前を特定できなく
なる。GTFS のテーブルは複合ユニークと部分インデックスを多用する（設計書 D）ため、
M2 でモデルを足す前にここを決めておく。
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
