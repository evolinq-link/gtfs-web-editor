"""jobs.type に IMPORT_GIS_LAYER を追加する

GIS分析レイヤ(Shapefile)の取り込みも既存の Job の枠組み(進捗・失敗記録・
キャンセル)にそのまま乗せる(`app/models/gis_layer.py`/`gis_import_service.py`
参照)。`jobs.type` は CHECK 制約で語彙を固定しているため、新しい種別を
足すには制約自体を張り替える必要がある。

Revision ID: 0017
Revises: 0016
Create Date: 2026-08-16

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = (
    "IMPORT_ZIP",
    "IMPORT_URL",
    "IMPORT_REPOSITORY",
    "EXPORT",
    "VALIDATE",
    "APPLY_DIFF",
    "DATASET_DUPLICATE",
    "DATASET_DELETE",
    "RECALC_SHAPE_GEOM",
    "CASCADE_DELETE",
    "RT_POLL",
    "RT_REMATCH",
    "RT_PURGE",
)
NEW_TYPES = (*OLD_TYPES, "IMPORT_GIS_LAYER")


def _check_sql(types: tuple[str, ...]) -> str:
    return "type IN ({})".format(", ".join(f"'{t}'" for t in types))


def upgrade() -> None:
    op.drop_constraint(op.f("ck_jobs_type_valid"), "jobs", type_="check")
    op.create_check_constraint("type_valid", "jobs", _check_sql(NEW_TYPES))


def downgrade() -> None:
    op.drop_constraint(op.f("ck_jobs_type_valid"), "jobs", type_="check")
    op.create_check_constraint("type_valid", "jobs", _check_sql(OLD_TYPES))
