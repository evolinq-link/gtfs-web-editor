"""Background Job の状態管理（要件37 / 設計書 E-6 / API 設計 8章）。

Celery の Result Backend に依存せず `jobs` テーブルを正とする。理由:
  - 進捗（`progress` / `step`）と成果物参照を持たせたい
  - Celery の結果は期限切れで消えるが、Job の履歴は残したい
  - 「実行中の Job があるか」を SQL で引きたい（UI のバッジ表示）
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import CursorResult, select, text, update
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ServiceUnavailableError
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.gis_layer import GisImportBatch
from app.models.operations import Job
from app.models.user import User

logger = get_logger(__name__)


class JobCancelledError(Exception):
    """長時間処理の途中で協調キャンセルを確認した（出荷レビュー P1-2）。

    Celery タスクの `except` 側で拾い、`failed` ではなく `canceled` として
    確定させるための専用の型。HTTP には出てこない（API へ返す前に
    Worker 内で完結する）ため `AppError` は継承しない。
    """


def _now() -> datetime:
    return datetime.now(UTC)


def create(
    session: Session,
    *,
    job_type: str,
    dataset_id: int | None = None,
    project_id: int | None = None,
    params: dict[str, Any] | None = None,
    actor: User | None = None,
) -> Job:
    """Job を queued で作る。

    `params` に秘密情報を入れない（設計書 I-5）。認証情報は環境変数の
    参照名だけを持たせる。
    """
    job = Job(
        type=job_type,
        status="queued",
        dataset_id=dataset_id,
        project_id=project_id,
        params=params or {},
        created_by=actor.id if actor else None,
    )
    session.add(job)
    session.flush()

    logger.info(
        "job queued",
        extra={"extra_fields": {"job_id": job.id, "type": job_type, "dataset_id": dataset_id}},
    )
    return job


def enqueue_job(
    session: Session,
    job: Job,
    task: Any,
    *,
    on_enqueue_failure: Callable[[Session], None] | None = None,
) -> None:
    """コミット済みの Job を Celery へ送る（出荷レビュー P1-3）。

    `task.delay(job.id)` の送信自体が失敗した場合（ブローカ障害等）、
    コミット済みの Job を `queued` のまま孤立させない。**同じ `session` の
    直前の commit は既に成功しているため、新しい接続は要らない**——このまま
    Job を `failed` へ倒し、`on_enqueue_failure` で呼び出し元固有の後始末
    （`Dataset.status` の解除、`GisImportBatch` の失敗化、一時ファイルの
    削除）を行ってから commit する。呼び出し元には 503 を返し、同じ操作を
    再試行できることを示す（`ensure_no_running` を永久にブロックしない）。
    """
    try:
        task.delay(job.id)
    except Exception as exc:
        job.status = "failed"
        job.step = None
        job.error_code = "QUEUE_UNAVAILABLE"
        job.error_message = "キューへの送信に失敗しました。"
        job.finished_at = _now()
        if on_enqueue_failure is not None:
            on_enqueue_failure(session)
        session.commit()
        logger.error(
            "failed to enqueue job",
            extra={"extra_fields": {"job_id": job.id, "type": job.type}},
        )
        raise ServiceUnavailableError() from exc


def get(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise NotFoundError("ジョブが見つかりません。")
    return job


def ensure_no_running(
    session: Session, *, job_types: tuple[str, ...], dataset_id: int | None = None
) -> None:
    """同種の Job が実行中なら 409（API 設計 5-2）。

    Import を並行させると同じ Dataset へ二重に積み込んでしまう。
    """
    statement = select(Job).where(Job.type.in_(job_types), Job.status.in_(("queued", "running")))
    if dataset_id is not None:
        statement = statement.where(Job.dataset_id == dataset_id)

    existing = session.scalars(statement.limit(1)).first()
    if existing is not None:
        raise ConflictError(
            "同じ種類の処理が実行中です。完了を待ってから再度実行してください。",
            code="JOB_ALREADY_RUNNING",
            details={"running_job_id": existing.id, "type": existing.type},
        )


def mark_running(session: Session, job_id: int) -> bool:
    """`queued` からのみ `running` へ（出荷レビュー P1-2）。

    素の ORM 代入では `WHERE` 句が無く、`canceled`/`completed`/`failed` を
    `running` へ巻き戻せてしまう。SQL レベルの条件付き UPDATE にすることで、
    Celery の再配送（`task_acks_late=True`）で同じ Job が二重に実行に入る
    ことも防ぐ（フェンシング）。戻り値は遷移できたかどうか——false なら
    呼び出し元は実処理を始めてはならない（既に終端状態か、他の実行が
    running へ進めている）。
    """
    # 実体は CursorResult であり rowcount を持つ（session_repository.py と同じ理由）。
    token = uuid4().hex
    now = _now()
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued")
            .values(
                status="running",
                started_at=now,
                progress=0,
                execution_token=token,
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=120),
            )
        ),
    )
    session.flush()
    if result.rowcount == 1:
        session.info.setdefault("job_tokens", {})[job_id] = token
        from app.services.job_lease import start_heartbeat

        start_heartbeat(job_id, token)
    return result.rowcount == 1


def mark_canceled(session: Session, job: Job) -> None:
    if not can_finish(session, job):
        return
    job.status = "canceled"
    job.step = None
    job.finished_at = _now()
    session.flush()

    logger.info(
        "job canceled",
        extra={"extra_fields": {"job_id": job.id, "type": job.type}},
    )


def try_start(session: Session, job_id: int) -> Job | None:
    """タスク入口のフェンシング（出荷レビュー P1-2）。

    `running` へ遷移できれば、そのまま実処理を開始してよい Job を返す。
    遷移できない場合は副作用なしで None を返す。running の取消を確定できる
    のは本体を所有するWorkerだけであり、重複配送側が状態を解除してはならない。
    """
    if mark_running(session, job_id):
        return session.get(Job, job_id)

    return None


def update_progress(session: Session, job: Job, *, step: str, percent: int) -> None:
    job.step = step
    job.progress = max(0, min(100, percent))
    session.flush()


def report_progress(
    job_id: int, *, step: str, percent: int, execution_token: str | None = None
) -> None:
    """本体トランザクションと**別接続**で進捗だけ即 commit する（出荷レビュー P1-1）。

    取り込み本体（`import_service.run_import`）は最後まで 1 トランザクションで
    確定させたいが、それだと `GET /api/jobs/{id}` のポーリングに進捗が反映
    されない。ここだけ別セッションを使い、本体データの確定を待たずに
    `jobs.progress`/`step` を先に見せる。本体セッション側では `jobs` 行を
    更新しない（ロック競合を避ける）。
    """
    from app.db import get_session_factory

    try:
        with get_session_factory()() as session:
            # 補助的な進捗表示のために本体を無期限に待たせない。
            session.execute(text("SET LOCAL lock_timeout = '1s'"))
            session.execute(text("SET LOCAL statement_timeout = '2s'"))
            statement = update(Job).where(Job.id == job_id, Job.status == "running")
            if execution_token is not None:
                statement = statement.where(
                    Job.execution_token == execution_token, Job.lease_expires_at > _now()
                )
            session.execute(statement.values(step=step, progress=max(0, min(100, percent))))
            session.commit()
    except Exception:
        # 進捗表示は付加価値であり、ここでの失敗で取り込み本体を止めない。
        logger.warning("failed to report job progress", extra={"extra_fields": {"job_id": job_id}})


def mark_completed(session: Session, job: Job, result: dict[str, Any]) -> None:
    checkpoint(session, job.id, final=True)
    job.status = "completed"
    job.progress = 100
    job.step = None
    job.result = result
    job.finished_at = _now()
    session.flush()

    logger.info(
        "job completed",
        extra={"extra_fields": {"job_id": job.id, "type": job.type}},
    )


def mark_failed(session: Session, job: Job, *, code: str, message: str) -> None:
    """失敗として記録する。

    **`error_message` に Stack Trace を入れない**（要件38）。詳細は
    アプリログに残し、`request_id` で突合する。
    """
    if not can_finish(session, job):
        return
    job.status = "failed"
    job.step = None
    job.error_code = code
    job.error_message = message
    job.finished_at = _now()
    session.flush()

    logger.warning(
        "job failed",
        extra={"extra_fields": {"job_id": job.id, "type": job.type, "code": code}},
    )


def request_cancel(session: Session, job: Job) -> bool:
    """協調的キャンセルを要求する（API 設計 8章）。

    `queued` なら即座に canceled。`running` ならフラグを立て、Worker が
    次のチェックポイントで停止する。SQL レベルの条件付き UPDATE にして
    いるのは、判定と更新の間に Worker が状態を進めてしまう競合を避ける
    ため（出荷レビュー P1-2、`mark_running` と同じ理由）。
    """
    # 実体は CursorResult であり rowcount を持つ（session_repository.py と同じ理由）。
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(Job)
            .where(Job.id == job.id, Job.status == "queued")
            .values(status="canceled", step=None, finished_at=_now())
        ),
    )
    if result.rowcount == 1:
        session.flush()
        session.refresh(job)
        _release_queued_import(session, job)
        return True

    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(Job)
            .where(Job.id == job.id, Job.status == "running")
            .values(cancel_requested=True)
        ),
    )
    session.flush()
    if result.rowcount == 1:
        session.refresh(job)
        return True

    return False


def status_after_canceled_import(job: Job) -> str:
    """中止した取り込みの後に Dataset へ戻す状態。

    **中止は失敗ではない。** データは取り込み前のまま（1 トランザクションで
    巻き戻る）なので、受付時の状態へ戻す。`import_failed` にすると、概要画面が
    「直前の取り込みが失敗しました」と出してしまう。受付時の状態を持たない
    古い Job だけは従来どおり `import_failed` にする。
    """
    previous = (job.params or {}).get("previous_status")
    if isinstance(previous, str) and previous and previous != "importing":
        return previous
    return "import_failed"


def _release_queued_import(session: Session, job: Job) -> None:
    """待機Jobの取消と同じトランザクションで、その受付時の状態を解除する。"""
    import_types = ("IMPORT_ZIP", "IMPORT_URL", "IMPORT_REPOSITORY")
    if job.type in import_types and job.dataset_id is not None:
        another_import = session.scalar(
            select(Job.id)
            .where(
                Job.dataset_id == job.dataset_id,
                Job.id != job.id,
                Job.type.in_(import_types),
                Job.status.in_(("queued", "running")),
            )
            .limit(1)
        )
        if another_import is None:
            dataset = session.get(Dataset, job.dataset_id)
            if dataset is not None and dataset.status == "importing":
                dataset.status = status_after_canceled_import(job)
    elif job.type == "IMPORT_GIS_LAYER" and (batch_id := job.params.get("batch_id")):
        batch = session.get(GisImportBatch, batch_id)
        if batch is not None and batch.status == "processing":
            batch.status = "failed"
            batch.error_message = "キャンセルされました。"
    session.flush()


def discard_canceled_upload(job: Job) -> None:
    """取消のDB commit後に呼ぶ。削除失敗で確定済みの取消を失敗扱いにしない。"""
    if job.status != "canceled" or job.type not in ("IMPORT_ZIP", "IMPORT_GIS_LAYER"):
        return
    if temp_path := job.params.get("temp_path"):
        try:
            Path(temp_path).unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "failed to remove canceled upload", extra={"extra_fields": {"job_id": job.id}}
            )


def is_cancelled(session: Session, job_id: int, *, for_update: bool = False) -> bool:
    """必要な列だけ再読込する。本体の未保存変更やORMキャッシュは破棄しない。

    最終確定前だけfor_updateで取消APIと直列化する。その後は別接続への進捗通知を
    行わずcommitする（Job行のロックを持ったまま別接続で更新すると待ち合う）。
    """
    statement = select(
        Job.status, Job.cancel_requested, Job.execution_token, Job.lease_expires_at
    ).where(Job.id == job_id)
    if for_update:
        statement = statement.with_for_update()
    with session.no_autoflush:
        row = session.execute(statement).one_or_none()
    token = session.info.get("job_tokens", {}).get(job_id)
    if token is not None and (
        row is None
        or row.status != "running"
        or row.execution_token != token
        or row.lease_expires_at is None
        or row.lease_expires_at <= _now()
    ):
        from app.services.job_lease import LeaseLostError

        raise LeaseLostError("Job execution lease was lost")
    return bool(row and (row.status == "canceled" or row.cancel_requested))


def checkpoint(session: Session, job_id: int | None, *, final: bool = False) -> None:
    if job_id is not None and is_cancelled(session, job_id, for_update=final):
        raise JobCancelledError()


def can_finish(session: Session, job: Job) -> bool:
    with session.no_autoflush:
        row = session.execute(
            select(Job.status, Job.execution_token).where(Job.id == job.id).with_for_update()
        ).one_or_none()
    token = session.info.get("job_tokens", {}).get(job.id)
    return bool(
        row
        and row.status in ("queued", "running")
        and (token is None or token == row.execution_token)
    )


def oldest_stalled_queued(session: Session, *, older_than: timedelta) -> Job | None:
    """`older_than` を超えて queued のままの Job のうち、最も古いもの。

    Worker が止まっている・キューから取り出されていない兆候。`/api/health`
    が外形監視へ伝えるために使う（部分インデックス ix_jobs_status_active が効く）。
    """
    return session.scalars(
        select(Job)
        .where(Job.status == "queued", Job.queued_at < _now() - older_than)
        .order_by(Job.queued_at)
        .limit(1)
    ).first()
