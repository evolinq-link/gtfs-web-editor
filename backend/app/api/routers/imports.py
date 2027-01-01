"""GTFS の取り込みエンドポイント（要件9 / API 設計 5-2）。"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentAuth, DbSession, RequireDatasetImport
from app.api.schemas.dataset import (
    ImportLimits,
    ImportRepositoryRequest,
    ImportUrlRequest,
    JobAccepted,
)
from app.config import get_settings
from app.gtfs.errors import UnsupportedMediaTypeError, UploadTooLargeError
from app.integrations.archive import looks_like_zip
from app.integrations.http_fetcher import validate_url
from app.integrations.storage import get_file_store
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.operations import Job
from app.services import feed_registry_service, import_service, job_service

logger = get_logger(__name__)

router = APIRouter(prefix="/api/datasets", tags=["import"])

# 上限は Dataset に依らないため別のプレフィックスに置く
limits_router = APIRouter(prefix="/api/import", tags=["import"])


@limits_router.get(
    "/limits",
    response_model=ImportLimits,
    summary="取り込みの上限",
    description=(
        "**投げる前に上限を見せるための API**（UI 設計 13-1）。値は環境変数で"
        "変わるので、フロントに定数を持たせない。"
    ),
)
def import_limits(auth: CurrentAuth) -> ImportLimits:
    settings = get_settings()
    return ImportLimits(
        max_upload_size=settings.gtfs_max_upload_size,
        max_extracted_size=settings.gtfs_max_extracted_size,
        max_entries=settings.gtfs_max_entries,
        max_compression_ratio=settings.gtfs_max_compression_ratio,
        download_timeout=settings.gtfs_download_timeout,
    )


# 受信の読み出し単位
CHUNK_SIZE = 1024 * 1024


@router.post(
    "/{dataset_id}/import/upload",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="GTFS ZIP をアップロードして取り込む",
    responses={
        413: {"description": "UPLOAD_TOO_LARGE"},
        415: {"description": "UNSUPPORTED_MEDIA_TYPE"},
        409: {"description": "DATASET_BUSY / JOB_ALREADY_RUNNING"},
    },
)
async def import_upload(
    dataset: RequireDatasetImport,
    auth: CurrentAuth,
    db: DbSession,
    file: UploadFile = File(description="GTFS ZIP"),
    replace: bool = Form(default=True),
) -> JobAccepted:
    """ZIP を受け取り、取り込み Job を積む。

    **受信しながらサイズ上限を実測で監視する**（設計書 I-3）。
    `Content-Length` の申告値を信用しない。
    """
    settings = get_settings()
    store = get_file_store()

    # 申告値で早期に弾く（本命は下の実測チェック）
    declared = None
    if file.size is not None:
        declared = file.size
        if declared > settings.gtfs_max_upload_size:
            raise UploadTooLargeError(settings.gtfs_max_upload_size, declared)

    temp_path = store.temp_path(f"upload-{uuid.uuid4().hex}.zip")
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

        # Content-Type を信用せず先頭バイトで判定する（設計書 I-3）
        if not looks_like_zip(head):
            raise UnsupportedMediaTypeError(
                "ZIP ファイルではありません。GTFS は ZIP 形式で配布されます。"
            )
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    try:
        job = import_service.prepare_import(
            db,
            dataset,
            actor=auth.user,
            source_type="upload",
            temp_path=str(temp_path),
            original_filename=file.filename or "gtfs.zip",
            replace=replace,
        )
        # Worker より先にコミットする(`validation.py::run_validation` 参照)。
        db.commit()
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    _enqueue_import(db, job, dataset, temp_path)

    logger.info(
        "gtfs upload accepted",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "job_id": job.id,
                "bytes": written,
                "filename": file.filename,
            }
        },
    )
    return JobAccepted(job_id=job.id, type=job.type, status=job.status)


@router.post(
    "/{dataset_id}/import/url",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="URL から GTFS ZIP を取得して取り込む",
    responses={
        422: {"description": "URL_NOT_ALLOWED（SSRF 検証）"},
        409: {"description": "DATASET_BUSY / JOB_ALREADY_RUNNING"},
    },
)
def import_url(
    payload: ImportUrlRequest,
    dataset: RequireDatasetImport,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
) -> JobAccepted:
    """URL を検証してから取り込み Job を積む。

    **SSRF 検証は同期的に行う**（API 設計 5-2）。明らかに不正な URL に対して
    「Job が失敗するのを待つ」体験を避けるため。実際のダウンロードと
    リダイレクト後の再検証は Worker が行う。
    """
    validated = validate_url(payload.url)
    logger.info(
        "import url validated",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "hostname": validated.hostname,
                "addresses": list(validated.addresses),
            }
        },
    )

    job = import_service.prepare_import(
        db,
        dataset,
        actor=auth.user,
        source_type="url",
        url=payload.url,
        replace=payload.replace,
    )
    # Worker より先にコミットする(`validation.py::run_validation` 参照)。
    db.commit()

    _enqueue_download(db, job, dataset)

    return JobAccepted(job_id=job.id, type=job.type, status=job.status)


def _enqueue_import(db: Session, job: Job, dataset: Dataset, temp_path: Path) -> None:
    """Celery へ積む。

    import を関数内で行うのは、Celery の app を読み込むと設定が確定するため。
    テストでは同期実行へ差し替える（`dependency_overrides` ではなく
    Celery の eager モードを使う）。

    送信自体が失敗したら、Dataset の `importing` を解除し、アップロード済みの
    一時 ZIP を掃除する（出荷レビュー P1-3。孤立させない）。
    """
    from app.jobs.tasks import import_gtfs_zip

    def cleanup(_: Session) -> None:
        dataset.status = "import_failed"
        temp_path.unlink(missing_ok=True)

    job_service.enqueue_job(db, job, import_gtfs_zip, on_enqueue_failure=cleanup)


def _enqueue_download(db: Session, job: Job, dataset: Dataset) -> None:
    from app.jobs.tasks import download_and_import_gtfs

    def cleanup(_: Session) -> None:
        dataset.status = "import_failed"

    job_service.enqueue_job(db, job, download_and_import_gtfs, on_enqueue_failure=cleanup)


# -----------------------------------------------------------------------------
# GTFS データリポジトリ（API 設計 5-2）
# -----------------------------------------------------------------------------
KeywordQuery = Query(default=None, max_length=100, description="事業者名・フィード名で絞り込む")
PrefectureQuery = Query(default=None, ge=1, le=47, description="都道府県コード（JIS X 0401）")
IncludeExpiredQuery = Query(default=False, description="有効期間が過ぎた版も出す（既定は出さない）")
LimitQuery = Query(default=50, ge=1, le=200)
OffsetQuery = Query(default=0, ge=0)


@limits_router.get(
    "/repositories",
    summary="利用可能な GTFS データリポジトリ",
    description=(
        "**到達できない場合も一覧に出す。** `available: false` と理由を返すので、"
        "画面は「リポジトリは使えないがアップロードはできる」状態を描ける。"
    ),
)
def list_repositories(auth: CurrentAuth) -> dict[str, Any]:
    return {"items": feed_registry_service.list_registries()}


@limits_router.get(
    "/repositories/{name}/feeds",
    summary="リポジトリのフィードを検索",
    description=(
        "事業者名・フィード名・都道府県で絞り込む。**ダウンロード URL は返さない**"
        "（取り込みはサーバが解決した URL で行う）。"
    ),
    responses={
        404: {"description": "FEED_NOT_FOUND_IN_REGISTRY（未知のリポジトリ名）"},
        409: {"description": "FEED_REGISTRY_NOT_CONFIGURED"},
        502: {"description": "FEED_REGISTRY_UNAVAILABLE"},
    },
)
def search_repository_feeds(
    name: str,
    auth: CurrentAuth,
    q: str | None = KeywordQuery,
    pref_id: int | None = PrefectureQuery,
    include_expired: bool = IncludeExpiredQuery,
    limit: int = LimitQuery,
    offset: int = OffsetQuery,
) -> dict[str, Any]:
    return feed_registry_service.search_feeds(
        name,
        keyword=q,
        prefecture_id=pref_id,
        include_expired=include_expired,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{dataset_id}/import/repository",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="GTFS データリポジトリから取り込む",
    description=(
        "リポジトリのフィードを取り込む。**URL は受け取らず**、"
        "`organization_id` / `feed_id` からサーバがその場で解決する"
        "（署名付き URL に期限があり、任意の URL を差し込ませないため）。"
        "解決後は URL 取り込みと同じ Job を通る。\n\n"
        "`rid` で現在以外の版（過去 3 回・予告 3 回）も選べる。"
        "改正前後を別 Dataset として比較したい場合に使う。"
    ),
    responses={
        404: {"description": "FEED_NOT_FOUND_IN_REGISTRY"},
        409: {"description": "DATASET_BUSY / JOB_ALREADY_RUNNING / FEED_REGISTRY_NOT_CONFIGURED"},
        422: {"description": "URL_NOT_ALLOWED（リポジトリが返した URL の検証）"},
        502: {"description": "FEED_REGISTRY_UNAVAILABLE"},
    },
)
def import_repository(
    payload: ImportRepositoryRequest,
    dataset: RequireDatasetImport,
    auth: CurrentAuth,
    db: DbSession,
) -> JobAccepted:
    job, feed = feed_registry_service.start_import(
        db,
        dataset,
        registry_name=payload.repository,
        organization_id=payload.organization_id,
        feed_id=payload.feed_id,
        replace=payload.replace,
        actor=auth.user,
        revision_role=payload.revision_role,
        rid=payload.rid,
    )
    # Worker より先にコミットする(`validation.py::run_validation` 参照)。
    db.commit()

    _enqueue_download(db, job, dataset)

    logger.info(
        "repository import queued",
        extra={"extra_fields": {"dataset_id": dataset.id, "job_id": job.id, "feed": feed.key}},
    )
    return JobAccepted(job_id=job.id, type=job.type, status=job.status)
