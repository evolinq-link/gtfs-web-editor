"""検査の実行契機に `diff_apply` を追加（要件25 / 設計書 E-8）

`validation_runs.trigger` の一覧に、差分を**適用した後**の検査が無かった
（あったのは `pre_diff_apply`）。要件25 は「適用後は必ず Validation を実行する」
と定めており、実行契機が記録できないと「いつ・なぜ走った検査か」が失われる。

Revision ID: 0008
Revises: 0007
Create Date: 2026-08-12

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALLOWED = "'import', 'manual', 'pre_export', 'pre_diff_apply', 'diff_apply'"
PREVIOUS = "'import', 'manual', 'pre_export', 'pre_diff_apply'"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_validation_runs_trigger_valid"), "validation_runs", type_="check")
    op.create_check_constraint(
        "trigger_valid", "validation_runs", f"trigger IN ({ALLOWED})"
    )


def downgrade() -> None:
    # 戻す前に、新しい値の行を `manual` へ寄せる（制約を張れなくなるのを避ける）
    op.execute("UPDATE validation_runs SET trigger = 'manual' WHERE trigger = 'diff_apply'")
    op.drop_constraint(op.f("ck_validation_runs_trigger_valid"), "validation_runs", type_="check")
    op.create_check_constraint(
        "trigger_valid", "validation_runs", f"trigger IN ({PREVIOUS})"
    )
