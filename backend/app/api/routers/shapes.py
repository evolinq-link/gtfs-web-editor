"""Shape 固有の操作（要件20 / 21 / 23 / API 設計 6-6）。

**保存はここだけが行う。** 経路探索（`/api/routing/*`）は読み取り専用で、
Preview を返すだけである（要件22）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.services import shape_edit_service

router = APIRouter(prefix="/api/datasets", tags=["shape-edit"])

VersionQuery = Query(default=None, description="shapes の version（必須）")


class ShapePointInput(BaseModel):
    """1 点。`shape_pt_sequence` は受け取らない（配列順から採番する）。"""

    shape_pt_lat: float = Field(ge=-90, le=90)
    shape_pt_lon: float = Field(ge=-180, le=180)
    shape_dist_traveled: float | None = Field(
        default=None, description="省略可。recalc_dist=true なら再計算で埋まる"
    )


class ReplacePointsRequest(BaseModel):
    version: int = Field(description="編集元 shapes の version")
    points: list[ShapePointInput] = Field(min_length=2)
    mode: str = Field(
        default="new_shape",
        pattern="^(new_shape|overwrite)$",
        description=(
            "new_shape（既定）= 新しい形状を作り指定した便だけ差し替える / "
            "overwrite = この形状を共有する全ての便に影響する"
        ),
    )
    new_shape_id: str | None = Field(default=None, max_length=255)
    apply_to_trip_pk: int | None = Field(
        default=None, description="mode=new_shape で必須。どの便を新形状へ向けるか"
    )
    recalc_dist: bool = Field(
        default=False, description="shape_dist_traveled を再計算するか（要件23）"
    )


class RecalcDistRequest(BaseModel):
    version: int | None = Field(default=None, description="dry_run=false のとき必須")
    dry_run: bool = Field(default=True, description="既定は true（書き換えない）")


@router.get(
    "/{dataset_id}/shapes/{pk}/usage",
    summary="この形状を使っている便",
    description=(
        "**保存前に共有状況を見せるための API。** 「この形状は 34 便で共有されて"
        "います」と分かれば、上書きか新規作成かを利用者が選べる（要件20）。"
    ),
)
def shape_usage(pk: int, dataset: RequireDatasetAccess, db: DbSession) -> dict[str, Any]:
    return shape_edit_service.usage(db, dataset, pk)


@router.put(
    "/{dataset_id}/shapes/{pk}/points",
    summary="点列の全置換（保存）",
    description=(
        "**既定は `mode=new_shape`。** 共有されている形状を既定で上書きすると、"
        "1 便を直したつもりで他の便の経路も変わる。上書きは `overwrite` を"
        "明示したときだけ行う（要件20 / API 設計 6-6）。"
    ),
    responses={
        409: {"description": "VERSION_CONFLICT / DUPLICATE_GTFS_ID"},
        422: {"description": "VALIDATION_ERROR（点が 2 未満・座標範囲外・便の指定漏れ）"},
    },
)
def replace_points(
    pk: int,
    payload: ReplacePointsRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return shape_edit_service.replace_points(
        db,
        dataset,
        pk,
        version=payload.version,
        points=[item.model_dump() for item in payload.points],
        mode=payload.mode,
        new_shape_id=payload.new_shape_id,
        apply_to_trip_pk=payload.apply_to_trip_pk,
        recalc_dist=payload.recalc_dist,
        actor=auth.user,
    )


@router.post(
    "/{dataset_id}/shapes/{pk}/recalc-dist",
    summary="shape_dist_traveled の再計算",
    description=(
        "**既定は `dry_run: true`**（要件23 の「不用意に書き換えない」）。"
        "算出方法（cumulative_geodesic）と影響行数を必ず返す。単位は"
        "取り込み時に推定した `dist_unit` に合わせる。"
    ),
    responses={409: {"description": "VERSION_CONFLICT"}, 422: {"description": "VALIDATION_ERROR"}},
)
def recalc_dist(
    pk: int,
    payload: RecalcDistRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return shape_edit_service.recalc_shape_dist(
        db,
        dataset,
        pk,
        version=payload.version,
        dry_run=payload.dry_run,
        actor=auth.user,
    )
