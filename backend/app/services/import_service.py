"""GTFS の取り込み（要件9 / 設計書 G-1）。

Router から呼ばれる同期部分（受け取り・検証・Job 登録）と、Worker から
呼ばれる非同期部分（実際の取り込み）を分けている。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.config import get_settings
from app.errors import AppError, ConflictError
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.spec import profile_for_version
from app.gtfs.validation.runner import run_validation
from app.integrations.archive import SafeZipArchive
from app.integrations.storage import FileStore, get_file_store
from app.logging import get_logger
from app.models.dataset import Dataset, DatasetFile
from app.models.operations import Job
from app.models.user import User
from app.repositories.gtfs_purge import clear_gtfs_data
from app.services import audit_service, job_service, validation_service

logger = get_logger(__name__)

# 取り込み後に統計を取り直すテーブル。行数が桁で変わるものに絞る。
_ANALYZE_TABLES = ("stop_times", "trips", "stops", "shape_points", "translations")


@dataclass(frozen=True, slots=True)
class ImportRequest:
    """取り込みの指示。Job の `params` に入る（秘密情報を含めない）。"""

    dataset_id: int
    source_type: str
    # 受信済みの一時ファイル（upload）または保存済み原本の相対パス
    temp_path: str | None = None
    original_filename: str | None = None
    url: str | None = None
    replace: bool = True


_LOCK_NOT_AVAILABLE_SQLSTATE = "55P03"


def _is_lock_not_available(exc: OperationalError) -> bool:
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return bool(sqlstate == _LOCK_NOT_AVAILABLE_SQLSTATE)


def prepare_import(
    session: Session,
    dataset: Dataset,
    *,
    actor: User,
    source_type: str,
    temp_path: str | None = None,
    original_filename: str | None = None,
    url: str | None = None,
    repository_id: str | None = None,
    replace: bool = True,
) -> Job:
    """同期部分。Job を作って返す（API は 202 を返す）。

    受付は Dataset 行の `FOR UPDATE NOWAIT` で直列化する。同じ Dataset への
    同時受付は待たずに 409 DATASET_BUSY とし、イベントループ上の同期 DB
    呼び出しで互いに待ち合うのを避ける。
    """
    # refresh / flush が失敗すると属性は期限切れになり、トランザクションも中断する。
    # その後に dataset.status を読むと再 SELECT が失敗するため、先に控えておく。
    status_before = dataset.status
    try:
        session.refresh(dataset, with_for_update={"nowait": True})
    except OperationalError as exc:
        if not _is_lock_not_available(exc):
            raise
        raise ConflictError(
            "この Dataset は取り込み処理中です。",
            code="DATASET_BUSY",
            details={"status": status_before},
        ) from exc

    if dataset.status == "importing":
        raise ConflictError(
            "この Dataset は取り込み処理中です。",
            code="DATASET_BUSY",
            details={"status": dataset.status},
        )

    job_service.ensure_no_running(
        session,
        job_types=("IMPORT_ZIP", "IMPORT_URL", "IMPORT_REPOSITORY"),
        dataset_id=dataset.id,
    )

    job_type = {"upload": "IMPORT_ZIP", "url": "IMPORT_URL"}.get(source_type, "IMPORT_REPOSITORY")

    job = job_service.create(
        session,
        job_type=job_type,
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={
            "source_type": source_type,
            "temp_path": temp_path,
            "filename": original_filename,
            # URL は秘密ではないが、認証情報付き URL を避けるため保存しない。
            # 取得先は datasets.source_url を正とする。
            "has_url": url is not None,
            # どのリポジトリのどのフィードから取ったか（取り込み元の追跡）
            "repository_id": repository_id,
            "replace": replace,
            # 中止したときに戻す状態（`job_service.status_after_canceled_import`）
            "previous_status": dataset.status,
        },
        actor=actor,
    )

    dataset.status = "importing"
    dataset.source_type = source_type
    if url is not None:
        dataset.source_url = url
    if repository_id is not None:
        dataset.source_repository_id = repository_id
    try:
        session.flush()
    except StaleDataError as exc:
        raise ConflictError(
            "この Dataset は取り込み処理中です。",
            code="DATASET_BUSY",
            details={"status": status_before},
        ) from exc

    return job


def run_import(
    session: Session,
    *,
    job: Job,
    dataset: Dataset,
    zip_path: Path,
    original_filename: str,
    actor: User | None = None,
    store: FileStore | None = None,
    replace: bool = True,
) -> dict[str, Any]:
    """非同期部分。Worker から呼ばれる。

    戻り値は Job の `result` に入る（API 設計 8章）。
    """
    settings = get_settings()
    store = store or get_file_store()
    started = datetime.now(UTC)
    collector = IssueCollector()

    def progress(step: str, percent: int) -> None:
        # **本体トランザクションはここで commit しない**（出荷レビュー P1-1）。
        # 取り込み全体を1トランザクションで確定させるため、ここは flush のみ。
        # ポーリング用の見え方は別接続の report_progress で即時反映する。
        session.flush()
        job_service.report_progress(
            job.id, step=step, percent=percent, execution_token=job.execution_token
        )
        # 主要な区切り（ファイルごと・原本保存前後）で協調キャンセルを確認する
        # （出荷レビュー P1-2）。テーブル1つぶんより長く待たせない。
        if job_service.is_cancelled(session, job.id):
            raise job_service.JobCancelledError()

    progress("ZIP を検証中", 2)

    # 新しい原本 ZIP の退避先（世代ごとに一意）。ここから先で何か失敗したら、
    # 旧原本には触れず、このパスに置いた分だけを掃除する（出荷レビュー P1-1）。
    relative: str | None = None

    try:
        with SafeZipArchive(zip_path) as archive:
            if replace:
                progress("既存データを削除中", 5)
                clear_gtfs_data(session, dataset.id)

            # 取り込み時は、まず取り込み元の版に合ったプロファイルで読む。
            # 版判定は Importer の中で行うため、暫定的に既定プロファイルを使う。
            importer = GtfsImporter(
                session,
                dataset_id=dataset.id,
                archive=archive,
                collector=collector,
                profile=dataset.validation_profile or settings.validation_profile,
                progress=progress,
            )
            result = importer.run()

            # --- 原本 ZIP を保存する（要件40）----------------------------------
            # Tier D のファイルは原本からしか Export できないため、保存の失敗は
            # 機能の欠落に直結する（設計書 D-15）。旧原本を上書きせず、
            # Job ごとに一意な新しいパスへ置く（ステージング）。
            progress("原本を保存中", 88)
            relative = store.original_zip_path(
                dataset.id, original_filename, generation=str(job.id)
            )
            stored = store.move_into(zip_path, relative)

        # --- Dataset のメタを更新（原本の切替を含む） --------------------------
        # `dataset.original_file_path` の更新は、他の GTFS 行と同じ
        # トランザクションでコミットされる。旧原本ファイルの実体削除は
        # 呼び出し元（tasks.py）がこの関数の成功後に行う。
        apply_import_result(session, dataset, result, actor=actor)

        dataset.original_filename = original_filename
        dataset.original_file_path = stored.relative_path
        dataset.original_file_size = stored.byte_size
        dataset.original_file_sha256 = stored.sha256
        session.flush()

        # --- Validation -------------------------------------------------------
        progress("検証中", 92)
        ctx = validation_service.build_context(
            session,
            dataset,
            profile=dataset.validation_profile,
            collector=collector,
            file_metas=result.file_metas,
            present_files=frozenset(archive_names(result)),
            row_counts=result.row_counts,
        )
        run_validation(ctx)

        run = validation_service.persist_run(
            session,
            dataset,
            ctx,
            trigger="import",
            started_at=started,
            job_id=job.id,
            actor=actor,
        )

        audit_service.record(
            session,
            action="IMPORT",
            actor=actor,
            dataset=dataset,
            summary=(
                f"{original_filename} を取り込み（{result.version.version} と判定 / "
                f"{sum(result.row_counts.values()):,} 行）"
            ),
            after={
                "gtfs_jp_version": result.version.version,
                "row_counts": result.row_counts,
            },
        )
        # 取消と最終確定を直列化する。ここ以後は進捗用の別接続を呼ばない。
        if job_service.is_cancelled(session, job.id, for_update=True):
            raise job_service.JobCancelledError()
    except Exception:
        if relative is not None:
            store.delete(relative)
        raise

    duration = (datetime.now(UTC) - started).total_seconds()
    logger.info(
        "gtfs import finished",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "version": result.version.version,
                "rows": sum(result.row_counts.values()),
                "duration_s": round(duration, 1),
                "errors": run.error_count,
            }
        },
    )

    return {
        "validation_run_id": run.id,
        "error_count": run.error_count,
        "warning_count": run.warning_count,
        "info_count": run.info_count,
        "gtfs_jp_version": result.version.version,
        "version_reason": result.version.reason,
        "version_confident": result.version.confident,
        "row_counts": result.row_counts,
        "total_rows": sum(result.row_counts.values()),
        "unknown_files": result.unknown_files,
        "file_count": len(result.file_metas),
        "duration_s": round(duration, 2),
    }


def archive_names(result: Any) -> list[str]:
    """取り込んだファイル名（既知 + 未知）。"""
    return sorted({*result.file_metas.keys(), *result.unknown_files})


def apply_import_result(
    session: Session,
    dataset: Dataset,
    result: Any,
    *,
    actor: User | None = None,
) -> None:
    """Importer の結果を Dataset のメタと `dataset_files` へ反映する。

    **再検証（`POST /api/datasets/{id}/validation/runs`）はここで書いた
    `dataset_files` と `row_counts` だけを頼りに文脈を復元する**（原本 ZIP は
    読み直さない）。したがってこの関数を通らない取り込みは再検証できない。
    Importer 自身に持たせないのは、取り込み処理と Dataset の状態管理を
    分けておくためである（要件51-7）。

    原本 ZIP の情報（`original_file_*`）は含めない。保存の成否は呼び出し側の
    関心であり、ZIP を持たない取り込み経路（テスト・将来の DB 間コピー）でも
    このメタは同じく必要になる。
    """
    dataset.gtfs_jp_version = result.version.version
    if dataset.validation_profile is None:
        dataset.validation_profile = profile_for_version(result.version.version)
    dataset.row_counts = dict(result.row_counts)
    dataset.feed_start_date = result.feed_start_date
    dataset.feed_end_date = result.feed_end_date
    dataset.has_passthrough_extensions = result.has_passthrough_extensions
    dataset.imported_at = datetime.now(UTC)
    dataset.updated_by = actor.id if actor else None
    session.flush()

    _record_dataset_files(session, dataset, result)


def _record_dataset_files(session: Session, dataset: Dataset, result: Any) -> None:
    """`dataset_files` を記録する（設計書 E-4）。

    **ラウンドトリップ（要件28）の鍵。** 元の列順・存在したファイル・
    エンコーディング・改行を残さないと Export で再現できない。
    """
    for filename, meta in result.file_metas.items():
        session.add(
            DatasetFile(
                dataset_id=dataset.id,
                filename=filename,
                present=True,
                recognized=True,
                header_columns=list(meta.header_columns),
                unknown_columns=list(meta.unknown_columns),
                row_count=meta.row_count,
                byte_size=meta.byte_size,
                encoding=meta.encoding,
                newline=meta.newline,
            )
        )

    # 未知ファイル（Tier D）。原本 ZIP から Export へ同梱する。
    for filename in result.unknown_files:
        session.add(
            DatasetFile(
                dataset_id=dataset.id,
                filename=filename,
                present=True,
                recognized=False,
            )
        )

    session.flush()


def vacuum_analyze_after_import() -> None:
    """取り込み後に VACUUM ANALYZE を掛ける。**トランザクションの外から呼ぶ。**

    2 つの理由で必要である。

      1. **統計** — 100 万行を入れた直後の統計は「空のテーブル」のままで、
         M4 以降の一覧クエリが極端に悪い実行計画を選ぶ。autovacuum を待つと
         最初の数分間だけ遅い、という説明の難しい挙動になる。
      2. **死んだ行の回収** — 再取り込み（replace）は同じ行数を DELETE してから
         INSERT する。回収前のページは再利用されないため、取り込みを繰り返すと
         テーブルが肥大し、実測で取り込み時間が 1.5 倍以上に伸びる。

    `VACUUM FULL` ではないので排他ロックは取らない（閲覧を止めない）。
    失敗しても取り込み自体は成功しているため、警告だけ出して続ける。
    """
    from app.db import get_engine

    try:
        # VACUUM はトランザクション内で実行できない
        engine = get_engine().execution_options(isolation_level="AUTOCOMMIT")
        with engine.connect() as connection:
            for table in _ANALYZE_TABLES:
                connection.execute(text(f"VACUUM (ANALYZE) {table}"))
    except Exception as exc:
        logger.warning(
            "vacuum after import failed",
            extra={"extra_fields": {"error": type(exc).__name__}},
        )


def fail_import(session: Session, *, job: Job, dataset: Dataset, error: Exception) -> None:
    """取り込み失敗を記録する。

    ZIP の危険性（Slip / Bomb）は展開時に判明するため、同期応答では返せない。
    Job の失敗として `error_code` に残す（API 設計 5-2）。
    """
    if isinstance(error, AppError):
        code = error.code
        message = error.message
    else:
        # 想定外の例外は利用者向けの定型文にする（要件38）。
        # 原因追跡はアプリログの request_id で行う。
        code = "INTERNAL_ERROR"
        message = "取り込み中に予期しないエラーが発生しました。管理者に連絡してください。"

    if not job_service.can_finish(session, job):
        return
    job_service.mark_failed(session, job, code=code, message=message)
    dataset.status = "import_failed"
    session.flush()
