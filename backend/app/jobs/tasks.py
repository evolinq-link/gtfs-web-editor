"""Celery タスク。

**タスクには処理を書かない。** Service を呼ぶ入口に留める（要件51-7）。
ここに書いてよいのは「トランザクション境界」と「失敗時の Job 記録」だけである。
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db import check_database, session_scope
from app.errors import AppError
from app.integrations.email import get_ses_client
from app.integrations.storage import get_file_store
from app.jobs.celery_app import celery_app
from app.logging import get_logger, new_request_id, request_id_var
from app.models.dataset import Dataset
from app.models.gis_layer import GisImportBatch
from app.models.operations import Job
from app.models.user import User
from app.services import (
    export_service,
    gis_import_service,
    import_service,
    job_service,
    password_reset_service,
    signup_service,
    validation_service,
)
from app.services.job_lease import current_token, execution

logger = get_logger(__name__)


def _protect_import_job(
    fn: Callable[..., dict[str, Any]],
) -> Callable[..., dict[str, Any]]:
    """例外がどこで起きても、必ず Job と Dataset を失敗状態に戻す。

    取り込みタスクは冒頭（担当ユーザーの参照など）で例外が起きると、
    `job_service.mark_running` にすら届かないまま終わる。関数内の
    try/except は「ここまで来たら失敗処理をする」という積み上げ方式のため、
    その手前で増えた処理（今回は DB スキーマとのずれ）を見落とし、Job は
    `queued`・Dataset は `importing` のまま固まってしまった（Dataset は
    `importing` の間、安全のため削除もできない）。関数全体をここで包み、
    内側の try/except をすり抜けた例外もここで必ず記録する。
    """

    @functools.wraps(fn)
    def wrapper(self: Any, job_id: int, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(self, job_id, *args, **kwargs)
        except Exception as exc:
            logger.exception(
                f"{fn.__name__} failed unexpectedly before recording its own failure",
                extra={"extra_fields": {"job_id": job_id}},
            )
            with session_scope() as session:
                job = session.get(Job, job_id)
                if job is None or job.status in ("completed", "failed", "canceled"):
                    return {"error": type(exc).__name__}
                if job.status == "running" and current_token(job_id) != job.execution_token:
                    return {"error": type(exc).__name__}
                dataset = session.get(Dataset, job.dataset_id) if job.dataset_id else None
                if dataset is not None:
                    import_service.fail_import(session, job=job, dataset=dataset, error=exc)
                else:
                    job_service.mark_failed(
                        session,
                        job,
                        code="INTERNAL_ERROR",
                        message="取り込み中に予期しないエラーが発生しました。管理者に連絡してください。",
                    )
            return {"error": type(exc).__name__}

    return wrapper


@celery_app.task(name="app.jobs.tasks.ping")
def ping() -> str:
    """Worker が生きているかを外から確かめるためのタスク。"""
    return "pong"


@celery_app.task(name="app.jobs.tasks.check_dependencies")
def check_dependencies() -> dict[str, Any]:
    """Worker プロセスから見た依存先の状態。

    API コンテナからは DB に到達できても Worker からは到達できない、という
    構成ミスが起こりうるため、Worker 側からも確認できる手段を用意する。
    """
    result: dict[str, Any] = {"database": "ok"}
    try:
        check_database()
    except Exception as exc:
        logger.warning("worker cannot reach database: %s", type(exc).__name__)
        result["database"] = "error"
    return result


# =============================================================================
@celery_app.task(name="app.jobs.tasks.gtfs.import_zip", bind=True, max_retries=None)
@execution
@_protect_import_job
def import_gtfs_zip(self: Any, job_id: int) -> dict[str, Any]:
    """GTFS ZIP を取り込む。

    ZIP の危険性（Slip / Bomb）は展開時に判明するため、ここで失敗として
    記録する。同期応答では返せない（API 設計 5-2）。
    """
    # Worker のログにも request_id を載せる（要件39）
    request_id_var.set(new_request_id())
    store = get_file_store()

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            logger.error("job not found", extra={"extra_fields": {"job_id": job_id}})
            return {"error": "job_not_found"}

        # 実行権がなければ関連行・ファイルを変更しない。
        if job_service.try_start(session, job.id) is None:
            return {"error": "already_terminal_or_running"}
        session.commit()

        dataset = session.get(Dataset, job.dataset_id) if job.dataset_id else None
        if dataset is None:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="Dataset が見つかりません。"
            )
            return {"error": "dataset_not_found"}

        actor = session.get(User, job.created_by) if job.created_by else None

        temp_path = job.params.get("temp_path")
        filename = job.params.get("filename") or "gtfs.zip"
        replace = bool(job.params.get("replace", True))

        if not temp_path:
            # `dataset.status` の解除を `fail_import` に一本化する（出荷レビュー P1-1）。
            import_service.fail_import(
                session,
                job=job,
                dataset=dataset,
                error=AppError("取り込むファイルの場所が記録されていません。"),
            )
            return {"error": "missing_temp_path"}

        zip_path = Path(temp_path)
        if not zip_path.is_file():
            import_service.fail_import(
                session,
                job=job,
                dataset=dataset,
                error=AppError("取り込むファイルが見つかりません。再度アップロードしてください。"),
            )
            return {"error": "temp_file_missing"}

        # 旧原本は本体コミットの成功後に削除する（出荷レビュー P1-1）。
        # 先に読んでおかないと、run_import が成功時に上書きしてしまう。
        previous_original_path = dataset.original_file_path

        try:
            result = import_service.run_import(
                session,
                job=job,
                dataset=dataset,
                zip_path=zip_path,
                original_filename=filename,
                actor=actor,
                store=store,
                replace=replace,
            )
        except job_service.JobCancelledError:
            # 失敗ではなくキャンセルとして確定する（出荷レビュー P1-2）。
            session.rollback()
            logger.info("gtfs import cancelled", extra={"extra_fields": {"job_id": job_id}})
            canceled_job = session.get(Job, job_id)
            canceled_dataset = session.get(Dataset, dataset.id)
            if canceled_job is not None:
                job_service.mark_canceled(session, canceled_job)
            if (
                canceled_job is not None
                and canceled_dataset is not None
                and canceled_dataset.status == "importing"
            ):
                canceled_dataset.status = job_service.status_after_canceled_import(canceled_job)
            session.commit()
            zip_path.unlink(missing_ok=True)
            return {"error": "canceled"}
        except Exception as exc:
            # ロールバックしてから失敗を記録する。取り込み途中のデータを
            # 残すと「半分だけ入った Dataset」になる。
            session.rollback()
            logger.exception(
                "gtfs import failed",
                extra={"extra_fields": {"job_id": job_id, "dataset_id": dataset.id}},
            )
            failed_job = session.get(Job, job_id)
            failed_dataset = session.get(Dataset, dataset.id)
            if failed_job is not None and failed_dataset is not None:
                import_service.fail_import(
                    session, job=failed_job, dataset=failed_dataset, error=exc
                )
            # 一時ファイルは残さない
            zip_path.unlink(missing_ok=True)
            return {"error": type(exc).__name__}

        job_service.mark_completed(session, job, result)

    # 本体コミットが成功した後にだけ、置き換えられた旧原本を消す
    # （ベストエフォート。失敗してもDB上は新版が正であり実害が無い）。
    if previous_original_path and previous_original_path != dataset.original_file_path:
        try:
            store.delete(previous_original_path)
        except Exception:
            logger.exception("failed to remove previous original")

    # **トランザクションの外で** 統計を取り直す（VACUUM は中で実行できない）。
    # ここを忘れると、取り込み直後だけ一覧が極端に遅い状態になる。
    try:
        import_service.vacuum_analyze_after_import()
    except Exception:
        logger.exception("post-import statistics refresh failed")
    return result


@celery_app.task(name="app.jobs.tasks.gtfs.import_url", bind=True, max_retries=None)
@execution
@_protect_import_job
def download_and_import_gtfs(self: Any, job_id: int) -> dict[str, Any]:
    """URL から取得して取り込む。

    **リダイレクト後の再検証はここで行う**（設計書 I-4）。API 側の同期検証は
    「明らかに不正な URL を早く弾く」ためのもので、実際の取得経路の安全性は
    ダウンローダが担保する。
    """
    request_id_var.set(new_request_id())
    store = get_file_store()

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"error": "job_not_found"}

        # 実行権がなければ関連行・ファイルを変更しない。
        if job_service.try_start(session, job.id) is None:
            return {"error": "already_terminal_or_running"}
        session.commit()

        dataset = session.get(Dataset, job.dataset_id) if job.dataset_id else None
        if dataset is None or not dataset.source_url:
            job_service.mark_failed(
                session,
                job,
                code="INTERNAL_ERROR",
                message="取得先の URL が記録されていません。",
            )
            return {"error": "missing_url"}

        actor = session.get(User, job.created_by) if job.created_by else None
        job_service.update_progress(session, job, step="ダウンロード中", percent=2)
        session.commit()

        import uuid

        from app.integrations.http_fetcher import download_gtfs_zip

        temp_path = store.temp_path(f"download-{uuid.uuid4().hex}.zip")

        try:
            download = download_gtfs_zip(dataset.source_url, temp_path)
        except Exception as exc:
            session.rollback()
            logger.warning(
                "gtfs download failed",
                extra={"extra_fields": {"job_id": job_id, "error": type(exc).__name__}},
            )
            failed_job = session.get(Job, job_id)
            failed_dataset = session.get(Dataset, dataset.id)
            if failed_job is not None and failed_dataset is not None:
                import_service.fail_import(
                    session, job=failed_job, dataset=failed_dataset, error=exc
                )
            temp_path.unlink(missing_ok=True)
            return {"error": type(exc).__name__}

        # 旧原本は本体コミットの成功後に削除する（出荷レビュー P1-1）。
        previous_original_path = dataset.original_file_path

        try:
            result = import_service.run_import(
                session,
                job=job,
                dataset=dataset,
                zip_path=download.path,
                original_filename=download.filename,
                actor=actor,
                store=store,
                replace=bool(job.params.get("replace", True)),
            )
        except job_service.JobCancelledError:
            session.rollback()
            logger.info("gtfs import cancelled", extra={"extra_fields": {"job_id": job_id}})
            canceled_job = session.get(Job, job_id)
            canceled_dataset = session.get(Dataset, dataset.id)
            if canceled_job is not None:
                job_service.mark_canceled(session, canceled_job)
            if (
                canceled_job is not None
                and canceled_dataset is not None
                and canceled_dataset.status == "importing"
            ):
                canceled_dataset.status = job_service.status_after_canceled_import(canceled_job)
            session.commit()
            download.path.unlink(missing_ok=True)
            return {"error": "canceled"}
        except Exception as exc:
            session.rollback()
            logger.exception(
                "gtfs import failed after download",
                extra={"extra_fields": {"job_id": job_id}},
            )
            failed_job = session.get(Job, job_id)
            failed_dataset = session.get(Dataset, dataset.id)
            if failed_job is not None and failed_dataset is not None:
                import_service.fail_import(
                    session, job=failed_job, dataset=failed_dataset, error=exc
                )
            download.path.unlink(missing_ok=True)
            return {"error": type(exc).__name__}

        result["source_url"] = download.url
        result["final_url"] = download.final_url
        job_service.mark_completed(session, job, result)

    if previous_original_path and previous_original_path != dataset.original_file_path:
        try:
            store.delete(previous_original_path)
        except Exception:
            logger.exception("failed to remove previous original")

    try:
        import_service.vacuum_analyze_after_import()
    except Exception:
        logger.exception("post-import statistics refresh failed")
    return result


@celery_app.task(name="app.jobs.tasks.gtfs.validate", bind=True, max_retries=None)
@execution
def validate_dataset(self: Any, job_id: int) -> dict[str, Any]:
    """Dataset を再検証する。原本 ZIP は読み直さない。"""
    request_id_var.set(new_request_id())

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"error": "job_not_found"}

        # 実行権がなければ関連行・ファイルを変更しない。
        if job_service.try_start(session, job.id) is None:
            return {"error": "already_terminal_or_running"}
        session.commit()

        dataset = session.get(Dataset, job.dataset_id) if job.dataset_id else None
        if dataset is None:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="Dataset が見つかりません。"
            )
            return {"error": "dataset_not_found"}

        actor = session.get(User, job.created_by) if job.created_by else None
        job_service.update_progress(session, job, step="検証中", percent=10)
        session.commit()

        profile = job.params.get("profile")

        try:
            run = validation_service.validate_dataset(
                session,
                dataset,
                trigger="manual",
                profile=profile,
                job_id=job.id,
                actor=actor,
            )
            job_service.checkpoint(session, job.id, final=True)
        except job_service.JobCancelledError:
            session.rollback()
            job_service.mark_canceled(session, job)
            return {"error": "canceled"}
        except Exception as exc:
            session.rollback()
            logger.exception("validation failed", extra={"extra_fields": {"job_id": job_id}})
            failed_job = session.get(Job, job_id)
            if failed_job is not None:
                job_service.mark_failed(
                    session,
                    failed_job,
                    code="INTERNAL_ERROR",
                    message="検証中に予期しないエラーが発生しました。",
                )
            return {"error": type(exc).__name__}

        result = {
            "validation_run_id": run.id,
            "profile": run.profile,
            "error_count": run.error_count,
            "warning_count": run.warning_count,
            "info_count": run.info_count,
        }
        job_service.mark_completed(session, job, result)
        return result


@celery_app.task(name="app.jobs.tasks.gtfs.export", bind=True, max_retries=None)
@execution
def export_gtfs_zip(self: Any, job_id: int) -> dict[str, Any]:
    """GTFS を ZIP へ書き出す（設計書 G-3）。

    **10 万行なら 3 秒で終わる**が、100 万行級では HTTP の待ち時間に収まらない。
    Job にしておけば、待ち方（進捗・キャンセル）を取り込みと同じ作法で扱える。
    """
    request_id_var.set(new_request_id())

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"error": "job_not_found"}

        # 実行権がなければ関連行・ファイルを変更しない。
        if job_service.try_start(session, job.id) is None:
            return {"error": "already_terminal_or_running"}
        session.commit()

        dataset = session.get(Dataset, job.dataset_id) if job.dataset_id else None
        if dataset is None:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="Dataset が見つかりません。"
            )
            return {"error": "dataset_not_found"}

        actor = session.get(User, job.created_by) if job.created_by else None
        if actor is None:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="実行者が見つかりません。"
            )
            return {"error": "actor_not_found"}

        job_service.update_progress(session, job, step="検査中", percent=10)
        session.commit()

        try:
            export = export_service.create_export(
                session,
                dataset,
                target_spec=job.params.get("target_spec"),
                skip_validation=bool(job.params.get("skip_validation")),
                ignore_errors=bool(job.params.get("ignore_errors")),
                actor=actor,
                job_id=job.id,
            )
        except job_service.JobCancelledError:
            session.rollback()
            job_service.mark_canceled(session, job)
            return {"error": "canceled"}
        except AppError as exc:
            session.rollback()
            failed = session.get(Job, job_id)
            if failed is not None:
                job_service.mark_failed(session, failed, code=exc.code, message=exc.message)
            return {"error": exc.code}
        except Exception as exc:
            session.rollback()
            logger.exception("export failed", extra={"extra_fields": {"job_id": job_id}})
            failed = session.get(Job, job_id)
            if failed is not None:
                job_service.mark_failed(
                    session,
                    failed,
                    code="INTERNAL_ERROR",
                    message="出力中に予期しないエラーが発生しました。",
                )
            return {"error": type(exc).__name__}

        result = {
            "export_id": export.id,
            "filename": export.filename,
            "byte_size": export.byte_size,
            "sha256": export.sha256,
            "target_spec": export.target_spec,
            "file_counts": export.file_counts,
            "error_count": export.error_count,
        }
        job_service.mark_completed(session, session.get(Job, job_id) or job, result)
        return result


@celery_app.task(name="app.jobs.tasks.gis.import_layer", bind=True, max_retries=None)
@execution
def import_gis_layer(self: Any, job_id: int) -> dict[str, Any]:
    """GIS分析レイヤを取り込む。

    `job.params["source"]` で経路を分岐する: `"upload"` は管理者がアップロード
    した Shapefile(.zip)、`"api"` は不動産情報ライブラリからの自動取得
    （実装計画「不動産情報ライブラリからのGISレイヤ自動取得」参照）。
    どちらも人口メッシュ等で数万〜数十万行になりうるため同期では終わらない。
    """
    request_id_var.set(new_request_id())

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            logger.error("job not found", extra={"extra_fields": {"job_id": job_id}})
            return {"error": "job_not_found"}

        # 実行権がなければ関連行・ファイルを変更しない。
        if job_service.try_start(session, job.id) is None:
            return {"error": "already_terminal_or_running"}
        session.commit()

        batch_id = job.params.get("batch_id")
        batch = session.get(GisImportBatch, batch_id) if batch_id else None
        if batch is None:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="取り込み履歴が見つかりません。"
            )
            return {"error": "batch_not_found"}

        source = job.params.get("source", "upload")
        if source == "api":
            result = _run_gis_fetch(session, job=job, batch=batch)
        else:
            result = _run_gis_upload(session, job=job, batch=batch)
        if result is None:
            return {"error": "gis_import_failed"}

        job_service.mark_completed(session, job, result)
    return result


def _run_gis_upload(session: Session, *, job: Job, batch: GisImportBatch) -> dict[str, Any] | None:
    """`source="upload"` の取り込み(Shapefile ZIP)。失敗時は None を返す。"""
    batch_id = batch.id
    temp_path = job.params.get("temp_path")
    if not temp_path:
        job_service.mark_failed(
            session,
            job,
            code="INTERNAL_ERROR",
            message="取り込むファイルの場所が記録されていません。",
        )
        batch.status = "failed"
        batch.error_message = "取り込むファイルの場所が記録されていません。"
        return None

    zip_path = Path(temp_path)
    if not zip_path.is_file():
        job_service.mark_failed(
            session,
            job,
            code="INTERNAL_ERROR",
            message="取り込むファイルが見つかりません。再度アップロードしてください。",
        )
        batch.status = "failed"
        batch.error_message = "取り込むファイルが見つかりません。"
        return None

    try:
        result = gis_import_service.run_import(session, job=job, batch=batch, zip_path=zip_path)
        job_service.checkpoint(session, job.id, final=True)
        return result
    except Exception as exc:
        # ロールバックしてから失敗を記録する。取り込み途中の行を残すと
        # 「半分だけ入った batch」になる。
        session.rollback()
        logger.exception(
            "gis layer import failed",
            extra={"extra_fields": {"job_id": job.id, "batch_id": batch_id}},
        )
        failed_job = session.get(Job, job.id)
        failed_batch = session.get(GisImportBatch, batch_id)
        if failed_job is not None and failed_batch is not None:
            gis_import_service.fail_import(session, job=failed_job, batch=failed_batch, error=exc)
        return None
    finally:
        zip_path.unlink(missing_ok=True)


def _run_gis_fetch(session: Session, *, job: Job, batch: GisImportBatch) -> dict[str, Any] | None:
    """`source="api"` の取り込み(不動産情報ライブラリ自動取得)。失敗時は None を返す。"""
    try:
        result = gis_import_service.run_fetch(session, job=job, batch=batch)
        job_service.checkpoint(session, job.id, final=True)
        return result
    except Exception as exc:
        session.rollback()
        logger.exception(
            "gis layer fetch failed",
            extra={"extra_fields": {"job_id": job.id, "batch_id": batch.id}},
        )
        failed_job = session.get(Job, job.id)
        failed_batch = session.get(GisImportBatch, batch.id)
        if failed_job is not None and failed_batch is not None:
            gis_import_service.fail_import(session, job=failed_job, batch=failed_batch, error=exc)
        return None


# =============================================================================
@celery_app.task(name="app.jobs.tasks.auth.send_password_reset_email")
def send_password_reset_email(user_id: int, token: str) -> dict[str, Any]:
    """パスワードリセットのメールを送る。

    Job テーブルには乗せない(進捗を見せる必要が無い、一度きりの通知)。
    平文トークンは呼び出し元(router)からのみ受け取り、DB には残さない
    （`PasswordResetToken` はハッシュしか持たない）。
    """
    request_id_var.set(new_request_id())

    with session_scope() as session:
        user = session.get(User, user_id)
        if user is None:
            logger.warning(
                "password reset email skipped: user not found",
                extra={"extra_fields": {"user_id": user_id}},
            )
            return {"error": "user_not_found"}

        subject, body = password_reset_service.build_reset_email(user, token)

    try:
        get_ses_client().send_email(to_address=user.email, subject=subject, body_text=body)
    except AppError as exc:
        # メール送信の失敗でリクエスト全体を失敗させない(既にトークンは
        # 発行済みで、利用者は再度リクエストできる)。
        logger.warning(
            "password reset email failed",
            extra={"extra_fields": {"user_id": user_id, "code": exc.code}},
        )
        return {"error": exc.code}

    logger.info("password reset email sent", extra={"extra_fields": {"user_id": user_id}})
    return {"sent": True}


@celery_app.task(name="app.jobs.tasks.auth.send_signup_verification_email")
def send_signup_verification_email(email: str, token: str) -> dict[str, Any]:
    """サインアップのメール確認リンクを送る。

    `send_password_reset_email` と同じ形だが、この時点ではまだ `User` が
    存在しないため `user_id` ではなく `email` を直接受け取る。
    """
    request_id_var.set(new_request_id())

    subject, body = signup_service.build_signup_verification_email(email, token)

    try:
        get_ses_client().send_email(to_address=email, subject=subject, body_text=body)
    except AppError as exc:
        # メール送信の失敗でリクエスト全体を失敗させない(既にトークンは
        # 発行済みで、利用者は再度リクエストできる)。
        logger.warning(
            "signup verification email failed",
            extra={"extra_fields": {"code": exc.code}},
        )
        return {"error": exc.code}

    logger.info("signup verification email sent")
    return {"sent": True}
