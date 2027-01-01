"""GIS分析レイヤ(Basicプラン向け)のエンドポイント。

3 つの異なる関心事を 1 ファイルにまとめている(責務は明確に分かれている):
  - 全国共通データの取り込み(管理者専用 / `RequireManageSettings`)
  - Project 単位の表示設定(`RequireProjectEditGtfs` + `RequireProjectGisAnalysis`)
  - 地図への配信(`RequireDatasetGisAnalysis`、`geo_service` と同じ bbox 契約)
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentAuth,
    DbSession,
    RequireDatasetGisAnalysis,
    RequireManageSettings,
    RequireProjectAccess,
    RequireProjectEditGtfs,
    RequireProjectGisAnalysis,
)
from app.api.schemas.dataset import JobAccepted
from app.api.schemas.gis_layer import (
    GisFetchRequest,
    GisImportBatchRead,
    ProjectGisLayerRead,
    ProjectGisLayerUpdate,
)
from app.api.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.config import get_settings
from app.gtfs.errors import UnsupportedMediaTypeError, UploadTooLargeError
from app.integrations.archive import looks_like_zip
from app.integrations.storage import get_file_store
from app.logging import get_logger
from app.models.gis_layer import GisImportBatch
from app.models.operations import Job
from app.repositories.pagination import normalize_page_params
from app.services import (
    gis_import_service,
    gis_layer_service,
    job_service,
    project_gis_layer_service,
)
from app.services.geo_service import MAX_LIMIT, parse_bbox

logger = get_logger(__name__)

# -----------------------------------------------------------------------------
# 管理者向け: 取り込み(全国共通データ)
# -----------------------------------------------------------------------------
admin_router = APIRouter(prefix="/api/gis-layers", tags=["gis-layers-admin"])

CHUNK_SIZE = 1024 * 1024

BBoxQuery = Query(
    default=None,
    description="minLon,minLat,maxLon,maxLat。PostGIS の GIST 索引で絞り込む",
)
LimitQuery = Query(default=None, ge=1, le=MAX_LIMIT)


@admin_router.get(
    "/reinfolib-status",
    summary="不動産情報ライブラリからの自動取得が使えるか",
    description="APIキー未設定の間、画面は自動取得を無効表示にする。",
)
def reinfolib_status(auth: RequireManageSettings) -> dict[str, bool]:
    return {"configured": get_settings().reinfolib_configured}


@admin_router.post(
    "/imports/upload",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="GIS分析レイヤの Shapefile(.zip) を取り込む",
    description=(
        "国土数値情報等が配布する Shapefile 一式(.shp/.shx/.dbf/.prj)を ZIP のまま"
        "アップロードする。全国共通の参照データであり、特定の Project には属さない"
        "ため管理者専用。"
    ),
    responses={
        413: {"description": "UPLOAD_TOO_LARGE"},
        415: {"description": "UNSUPPORTED_MEDIA_TYPE"},
        409: {"description": "JOB_ALREADY_RUNNING"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
async def create_import(
    auth: RequireManageSettings,
    db: DbSession,
    layer_type: str = Form(),
    prefecture_code: str = Form(),
    file: UploadFile = File(description="Shapefile 一式を含む ZIP"),
) -> JobAccepted:
    settings = get_settings()
    store = get_file_store()

    declared = file.size
    if declared is not None and declared > settings.gtfs_max_upload_size:
        raise UploadTooLargeError(settings.gtfs_max_upload_size, declared)

    temp_path = store.temp_path(f"gis-import-{uuid.uuid4().hex}.zip")
    written = 0
    head = b""

    try:
        with temp_path.open("wb") as handle:
            while chunk := await file.read(CHUNK_SIZE):
                if len(head) < 4:
                    head += chunk[: 4 - len(head)]

                written += len(chunk)
                if written > settings.gtfs_max_upload_size:
                    raise UploadTooLargeError(settings.gtfs_max_upload_size, written)

                handle.write(chunk)

        if written == 0:
            raise UnsupportedMediaTypeError("ファイルが空です。")
        if not looks_like_zip(head):
            raise UnsupportedMediaTypeError("ZIP ファイルではありません。")
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    try:
        job = gis_import_service.prepare_import(
            db,
            layer_type=layer_type,
            prefecture_code=prefecture_code,
            temp_path=str(temp_path),
            filename=file.filename or "gis-layer.zip",
            actor=auth.user,
        )
        # Worker より先にコミットする(`validation.py::run_validation` 参照)。
        db.commit()
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    _enqueue_gis_import(db, job, temp_path=temp_path)

    logger.info(
        "gis layer import accepted",
        extra={
            "extra_fields": {
                "job_id": job.id,
                "layer_type": layer_type,
                "prefecture_code": prefecture_code,
                "bytes": written,
            }
        },
    )
    return JobAccepted(job_id=job.id, type=job.type, status=job.status)


@admin_router.post(
    "/imports/fetch",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="不動産情報ライブラリからGIS分析レイヤを自動取得する",
    description=(
        "都道府県を指定するだけで、不動産情報ライブラリ(www.reinfolib.mlit.go.jp)"
        "から対象データを取得する。学校・医療機関・地価公示・地価調査・人口メッシュ"
        "(将来推計)・駅別乗降客数の6種別に対応する(標高・傾斜度メッシュは対応する"
        "一括取得手段が無いため非対応。Shapefileのアップロードを使う)。"
    ),
    responses={
        409: {"description": "JOB_ALREADY_RUNNING / REINFOLIB_NOT_CONFIGURED"},
        422: {"description": "VALIDATION_ERROR(この種別は自動取得に対応していない 等)"},
    },
)
def create_fetch(
    payload: GisFetchRequest, auth: RequireManageSettings, db: DbSession
) -> JobAccepted:
    job = gis_import_service.prepare_fetch(
        db,
        layer_type=payload.layer_type,
        prefecture_code=payload.prefecture_code,
        year=payload.year,
        actor=auth.user,
    )
    # Worker より先にコミットする(`validation.py::run_validation` 参照)。
    db.commit()

    _enqueue_gis_import(db, job)

    logger.info(
        "gis layer fetch accepted",
        extra={
            "extra_fields": {
                "job_id": job.id,
                "layer_type": payload.layer_type,
                "prefecture_code": payload.prefecture_code,
            }
        },
    )
    return JobAccepted(job_id=job.id, type=job.type, status=job.status)


@admin_router.get(
    "/imports",
    response_model=PageResponse[GisImportBatchRead],
    summary="取り込み履歴の一覧",
)
def list_imports(
    auth: RequireManageSettings,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
) -> PageResponse[GisImportBatchRead]:
    resolved_page, resolved_size = normalize_page_params(page, page_size)
    result = gis_import_service.list_batches(db, page=resolved_page, page_size=resolved_size)
    return to_page_response(result, GisImportBatchRead)


@admin_router.get(
    "/imports/{batch_id}",
    response_model=GisImportBatchRead,
    summary="取り込み履歴の詳細",
)
def get_import(batch_id: int, auth: RequireManageSettings, db: DbSession) -> GisImportBatchRead:
    return GisImportBatchRead.model_validate(gis_import_service.get_batch(db, batch_id))


@admin_router.delete(
    "/imports/{batch_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="取り込み履歴を削除する(取り込んだ行も含めて)",
    description="誤った取り込みを batch 単位でやり直すために使う。",
)
def delete_import(batch_id: int, auth: RequireManageSettings, db: DbSession) -> None:
    gis_import_service.delete_batch(db, batch_id, actor=auth.user)


def _enqueue_gis_import(db: Session, job: Job, *, temp_path: Path | None = None) -> None:
    """Celery へ積む(`imports.py::_enqueue_import` と同じ理由で関数内 import)。

    送信自体が失敗したら、`GisImportBatch` を `failed` にして「処理中のまま
    残る」ことを防ぎ、アップロード経路なら一時 ZIP も掃除する
    （出荷レビュー P1-3）。
    """
    from app.jobs.tasks import import_gis_layer

    def cleanup(session: Session) -> None:
        batch = session.get(GisImportBatch, job.params["batch_id"])
        if batch is not None:
            batch.status = "failed"
            batch.error_message = "キューへの送信に失敗しました。"
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    job_service.enqueue_job(db, job, import_gis_layer, on_enqueue_failure=cleanup)


# -----------------------------------------------------------------------------
# Project 単位の表示設定
# -----------------------------------------------------------------------------
project_router = APIRouter(prefix="/api/projects", tags=["gis-layers"])


@project_router.get(
    "/{project_id}/gis-layers",
    response_model=list[ProjectGisLayerRead],
    summary="この Project の GIS分析レイヤ設定(7種別ぶん)",
    description="閲覧は役割を問わない。プランに関わらず現在の設定を返す。",
)
def get_project_gis_layers(
    project: RequireProjectAccess, db: DbSession
) -> list[ProjectGisLayerRead]:
    layers = project_gis_layer_service.get_layers(db, project)
    return [ProjectGisLayerRead.model_validate(layer) for layer in layers]


@project_router.put(
    "/{project_id}/gis-layers/{layer_type}",
    response_model=ProjectGisLayerRead,
    summary="この Project の GIS分析レイヤ設定を更新する",
    responses={
        403: {"description": "FORBIDDEN(役割不足) / この機能は Basic プラン限定です"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def update_project_gis_layer(
    layer_type: str,
    payload: ProjectGisLayerUpdate,
    project: RequireProjectEditGtfs,
    _plan: RequireProjectGisAnalysis,
    auth: CurrentAuth,
    db: DbSession,
) -> ProjectGisLayerRead:
    row = project_gis_layer_service.update_layer(
        db,
        project,
        layer_type,
        enabled=payload.enabled,
        prefecture_codes=payload.prefecture_codes,
        bbox=payload.bbox.model_dump() if payload.bbox else None,
        actor=auth.user,
    )
    return ProjectGisLayerRead.model_validate(row)


# -----------------------------------------------------------------------------
# 地図への配信(bbox 駆動)
# -----------------------------------------------------------------------------
dataset_router = APIRouter(prefix="/api/datasets", tags=["gis-layers"])


@dataset_router.get(
    "/{dataset_id}/gis-layers/{layer_type}/features",
    summary="GIS分析レイヤの GeoJSON(bbox 駆動)",
    description=(
        "Project 設定で有効化されている範囲(都道府県・矩形)と、地図の bbox の"
        "両方で絞り込む。無効化されている場合は 404。"
    ),
    responses={404: {"description": "このデータはこの Project で有効化されていません"}},
)
def gis_layer_features(
    layer_type: str,
    dataset: RequireDatasetGisAnalysis,
    db: DbSession,
    bbox: str | None = BBoxQuery,
    limit: int | None = LimitQuery,
) -> dict[str, Any]:
    collection = gis_layer_service.layer_features_geojson(
        db,
        dataset,
        layer_type,
        bbox=parse_bbox(bbox),
        limit=limit,
    )
    return collection.to_dict()


__all__ = ["admin_router", "dataset_router", "project_router"]
