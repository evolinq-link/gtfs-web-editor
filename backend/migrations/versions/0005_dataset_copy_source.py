"""Dataset 複製の出自（設計書 E-3 / E-11）

`source_type` に `copy` を追加し、**どの Dataset から複製したか**を記録する列を
足す。

`export_copy` は名前だけあって書き込まれたことがない値だった。「Export の複製」と
読めて実装の意図と合わないので、`copy`（他 Dataset の複製）に改める。未使用の
値なので既存行の移行は不要である。

出自を列で持つ理由: `source_url`（URL 取り込み）や `source_repository_id`
（リポジトリ取り込み）と同じで、**どこから来たデータかを Dataset 自身が答えられる**
ようにするため。監査ログにも残るが、一覧や概要から辿るには列が要る。
元の Dataset を消しても複製は残る（SET NULL）。

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-11

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # **制約を外す → 値を移す → 新しい制約を張る**、の順にする。値の書き換えを
    # 先にやると、その時点の CHECK に引っかかって移行そのものが失敗する
    op.drop_constraint(op.f("ck_datasets_source_type_valid"), "datasets", type_="check")
    op.execute("UPDATE datasets SET source_type = 'copy' WHERE source_type = 'export_copy'")
    op.create_check_constraint(
        "source_type_valid",
        "datasets",
        "source_type IN ('upload', 'url', 'repository', 'copy')",
    )

    op.add_column("datasets", sa.Column("copied_from_dataset_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_datasets_copied_from_dataset_id_datasets"),
        "datasets",
        "datasets",
        ["copied_from_dataset_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_datasets_copied_from_dataset_id_datasets"), "datasets", type_="foreignkey"
    )
    op.drop_column("datasets", "copied_from_dataset_id")

    # **戻せる downgrade にする。** `copy` の行があると旧 CHECK を張れないので、
    # 制約を外してから値を旧名へ移す（意味は同じ値である）
    op.drop_constraint(op.f("ck_datasets_source_type_valid"), "datasets", type_="check")
    op.execute("UPDATE datasets SET source_type = 'export_copy' WHERE source_type = 'copy'")
    op.create_check_constraint(
        "source_type_valid",
        "datasets",
        "source_type IN ('upload', 'url', 'repository', 'export_copy')",
    )
