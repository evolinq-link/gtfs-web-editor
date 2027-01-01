"""Trip 固有の操作（要件17 / 18 / API 設計 6-3・6-4）。

汎用 CRUD では表現できない 3 つを置く。

  - **複製**: 停車列と運行頻度をまとめて写す。ID は自動採番
  - **時刻シフト**: 全停車を一括でずらす。**既定は `dry_run`**
  - **停車列の全置換**: `stop_sequence` を配列順から採番する

`stops/{pk}/location` も地図ドラッグ用としてここに近い性質だが、
リソースが違うので `stops.py` に置く。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status

from app.api.deps import CurrentAuth, DbSession, RequireDatasetEditGtfs
from app.api.schemas.trip_edit import (
    ReplaceStopTimesRequest,
    ReplaceStopTimesResponse,
    TimeShiftRequest,
    TimeShiftResponse,
    TripCopyRequest,
    TripCopyResponse,
    UpdateStopTimeRequest,
    UpdateStopTimeResponse,
)
from app.services import trip_edit_service

router = APIRouter(prefix="/api/datasets", tags=["trip-edit"])


@router.post(
    "/{dataset_id}/trips/{trip_pk}/copy",
    response_model=TripCopyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trip を複製",
    description=(
        "停車時刻を 1 文で複製する。`service_pk` / `shape_pk` を省略すると"
        "**元 Trip と共有**する（Shape を無駄に増やさない / 要件17）。"
        "`time_shift_minutes` を指定すると「30 分後の便を作る」を 1 操作で行える。"
    ),
    responses={
        409: {"description": "VERSION_CONFLICT / DUPLICATE_GTFS_ID"},
        422: {"description": "VALIDATION_ERROR（参照先なし・シフト後が負）"},
    },
)
def copy_trip(
    trip_pk: int,
    payload: TripCopyRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> TripCopyResponse:
    result: dict[str, Any] = trip_edit_service.copy_trip(
        db,
        dataset,
        trip_pk,
        version=payload.version,
        new_trip_id=payload.new_trip_id,
        service_pk=payload.service_pk,
        shape_pk=payload.shape_pk,
        copy_frequencies=payload.copy_frequencies,
        time_shift_seconds=payload.shift_seconds(),
        actor=auth.user,
    )
    return TripCopyResponse.model_validate(result)


@router.post(
    "/{dataset_id}/trips/{trip_pk}/time-shift",
    response_model=TimeShiftResponse,
    summary="停車時刻を一括シフト",
    description=(
        "**既定は `dry_run: true`**（適用しない）。24 時間超をまたぐシフトは"
        "結果が直感に反するため、確定前に前後の値を見せる（要件18）。"
        "シフト後に負の時刻が生じる場合は適用前に 422 で拒否し、該当する"
        "`stop_sequence` を返す。"
    ),
    responses={
        409: {"description": "VERSION_CONFLICT"},
        422: {"description": "VALIDATION_ERROR（負の時刻・シフト量 0）"},
    },
)
def time_shift(
    trip_pk: int,
    payload: TimeShiftRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> TimeShiftResponse:
    result: dict[str, Any] = trip_edit_service.time_shift(
        db,
        dataset,
        trip_pk,
        version=payload.version,
        delta_seconds=payload.shift_seconds(),
        include_frequencies=payload.include_frequencies,
        dry_run=payload.dry_run,
        after_stop_sequence=payload.after_stop_sequence,
        actor=auth.user,
    )
    return TimeShiftResponse.model_validate(result)


@router.patch(
    "/{dataset_id}/trips/{trip_pk}/stop-times/{stop_time_pk}",
    response_model=UpdateStopTimeResponse,
    summary="停車時刻を編集（後続シフトと一括保存）",
    description=(
        "対象停車の到着・出発を更新し、`shift_following` が true なら同じ差だけ"
        "後続の停車もずらす。親 Trip をロックし、`version` 照合・対象更新・"
        "後続シフト・監査ログを 1 トランザクションで行う。version は 1 回だけ進む。"
        "元の到着・出発のどちらかが未設定の停車では `shift_following` を 422 で拒否する。"
    ),
    responses={
        409: {"description": "VERSION_CONFLICT"},
        422: {"description": "VALIDATION_ERROR / 負の時刻・空欄からの追従不可"},
    },
)
def update_stop_time(
    trip_pk: int,
    stop_time_pk: int,
    payload: UpdateStopTimeRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> UpdateStopTimeResponse:
    result: dict[str, Any] = trip_edit_service.update_stop_time(
        db,
        dataset,
        trip_pk,
        stop_time_pk,
        version=payload.version,
        arrival_time=payload.arrival_time,
        departure_time=payload.departure_time,
        shift_following=payload.shift_following,
        actor=auth.user,
    )
    return UpdateStopTimeResponse.model_validate(result)


@router.put(
    "/{dataset_id}/trips/{trip_pk}/stop-times",
    response_model=ReplaceStopTimesResponse,
    summary="停車列を全置換",
    description=(
        "`stop_sequence` は**配列の順序から 1 起点で自動採番**する"
        "（利用者に連番を手で管理させない / API 設計 6-4）。"
        "並べ替え・挿入・削除はこの API で行う。"
    ),
    responses={409: {"description": "VERSION_CONFLICT"}, 422: {"description": "VALIDATION_ERROR"}},
)
def replace_stop_times(
    trip_pk: int,
    payload: ReplaceStopTimesRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> ReplaceStopTimesResponse:
    result: dict[str, Any] = trip_edit_service.replace_stop_times(
        db,
        dataset,
        trip_pk,
        version=payload.version,
        stop_times=[item.model_dump(exclude_none=True) for item in payload.stop_times],
        actor=auth.user,
    )
    return ReplaceStopTimesResponse.model_validate(result)
