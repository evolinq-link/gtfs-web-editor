"""Stop 固有の操作（API 設計 6-2）。

地図上のマーカーをドラッグしたときに**全属性を送らせない**ための専用
エンドポイント。`geom` は緯度経度からの生成列なので自動で追従する
（設計書 D-5）。

Excel 出力・取り込みもここに置く（`fares.py` の Excel エンドポイントと
同じ理由 — 汎用のテーブル API とは別に、1 つの操作として扱う）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Response, UploadFile

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.api.schemas.gtfs import RowResponse, StopsTableRequest
from app.api.schemas.trip_edit import StopLocationRequest
from app.services import gtfs_write_service, stops_excel_service

router = APIRouter(prefix="/api/datasets", tags=["stops"])

EXCEL_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.patch(
    "/{dataset_id}/stops/{pk}/location",
    response_model=RowResponse,
    summary="停留所の位置だけを更新（地図ドラッグ用）",
    description=(
        "緯度経度のみを更新する（要件19）。`version` 必須。監査ログには通常の更新として残る。"
    ),
    responses={409: {"description": "VERSION_CONFLICT"}, 422: {"description": "VALIDATION_ERROR"}},
)
def update_location(
    pk: int,
    payload: StopLocationRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> RowResponse:
    row = gtfs_write_service.update_row(
        db,
        dataset,
        "stops",
        pk,
        {
            "version": payload.version,
            "stop_lat": payload.stop_lat,
            "stop_lon": payload.stop_lon,
        },
        actor=auth.user,
    )
    return RowResponse.model_validate(row)


@router.get(
    "/{dataset_id}/stops/excel/export",
    summary="停留所を Excel で出力",
    description=(
        "stops.txt の列をそのまま Excel にする（参照列は GTFS ID の文字列）。"
        "1 件も無い Dataset では、取り込みの実例としてサンプル行を出す。"
    ),
    responses={200: {"content": {EXCEL_MEDIA_TYPE: {}}}},
)
def export_stops_excel(dataset: RequireDatasetAccess, db: DbSession) -> Response:
    content, is_sample = stops_excel_service.export_workbook(db, dataset)
    filename = "stops_sample.xlsx" if is_sample else "stops.xlsx"
    return Response(
        content=content,
        media_type=EXCEL_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/{dataset_id}/stops/excel/preview",
    summary="Excel の停留所を読んで取り込み結果を返す（書き込まない）",
    description=(
        "`/stops/excel/export` が出す形（1 行目が列名）をそのまま読む。"
        "stop_id が既にあれば更新、無ければ新規作成として扱う。"
        "実際に適用した場合と同じ経路で検証し、最後にロールバックする。"
    ),
    responses={409: {"description": "DATASET_READONLY / DATASET_BUSY"}},
)
async def preview_stops_excel(
    dataset: RequireDatasetEditGtfs,
    db: DbSession,
    file: UploadFile = File(description="停留所の表（.xlsx）"),
) -> dict[str, Any]:
    content = await file.read()
    return stops_excel_service.preview(db, dataset, content=content)


@router.post(
    "/{dataset_id}/stops/excel/apply",
    summary="Excel の停留所を取り込む",
    description="stop_id が既にあれば更新、無ければ新規作成する。行ごとに独立して判定する。",
    responses={409: {"description": "DATASET_READONLY / DATASET_BUSY"}},
)
async def apply_stops_excel(
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
    file: UploadFile = File(description="停留所の表（.xlsx）"),
) -> dict[str, Any]:
    content = await file.read()
    return stops_excel_service.apply_workbook(db, dataset, content=content, actor=auth.user)


@router.post(
    "/{dataset_id}/stops/table/preview",
    summary="表形式入力の停留所を検証し、自動設定される値を返す（書き込まない）",
    description=(
        "画面の一括入力から送られた行を、Excel 取り込みと同じ検証・自動採番"
        "（stop_id・stop_code・既定の緯度経度・種別）にかけて結果を返す。"
        "実際に適用した場合と同じ経路で検証し、最後にロールバックする。"
    ),
    responses={409: {"description": "DATASET_READONLY / DATASET_BUSY"}},
)
def preview_stops_table(
    payload: StopsTableRequest,
    dataset: RequireDatasetEditGtfs,
    db: DbSession,
) -> dict[str, Any]:
    return stops_excel_service.preview_table(db, dataset, rows=payload.rows)


@router.post(
    "/{dataset_id}/stops/table/apply",
    summary="表形式入力の停留所を取り込む",
    description="stop_id が既にあれば更新、無ければ新規作成する。行ごとに独立して判定する。",
    responses={409: {"description": "DATASET_READONLY / DATASET_BUSY"}},
)
def apply_stops_table(
    payload: StopsTableRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return stops_excel_service.apply_table(db, dataset, rows=payload.rows, actor=auth.user)
