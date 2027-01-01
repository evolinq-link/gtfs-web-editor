"""性能検証で見つかった索引の置き換え 2 件。

1. **stop_times の stop_pk 索引に trip_pk を足す。** 停留所一覧を「使用便数」で
   並び替えると、停留所ごとに `count(distinct trip_pk) WHERE stop_pk = …` を数える。
   `stop_pk` だけの索引では毎回表本体を読み、停留所 3 万件・停車時刻 100 万行の
   Dataset で 2 秒台かかっていた。`(stop_pk, trip_pk)` なら索引だけで数えられる。
2. **translations の値引き索引で field_value を language より前にする。** 一覧に
   読み仮名を添えるときは言語を指定せずに値で引くため、language が先にあると
   値で絞れず、Dataset 内の訳語を全件たどっていた。

**どちらも置き換えであって追加ではない。** 先頭の列が同じなので、これまでの
用途（停留所の被参照検出・バス停時刻表 / 言語を指定した値引き）はそのまま新しい
索引で引ける。索引の数を増やさないので、取り込み（COPY）の負担も増えない。

Revision ID: 0026
Revises: 0025
Create Date: 2026-10-07

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VALUE_LOOKUP_OLD = ["dataset_id", "table_name", "field_name", "language", "field_value"]
_VALUE_LOOKUP_NEW = ["dataset_id", "table_name", "field_name", "field_value", "language"]


def upgrade() -> None:
    op.create_index(
        "ix_stop_times_stop_pk_trip_pk", "stop_times", ["stop_pk", "trip_pk"], unique=False
    )
    op.drop_index("ix_stop_times_stop_pk", table_name="stop_times")

    op.drop_index("ix_translations_value_lookup", table_name="translations")
    op.create_index(
        "ix_translations_value_lookup", "translations", _VALUE_LOOKUP_NEW, unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_translations_value_lookup", table_name="translations")
    op.create_index(
        "ix_translations_value_lookup", "translations", _VALUE_LOOKUP_OLD, unique=False
    )

    op.create_index("ix_stop_times_stop_pk", "stop_times", ["stop_pk"], unique=False)
    op.drop_index("ix_stop_times_stop_pk_trip_pk", table_name="stop_times")
