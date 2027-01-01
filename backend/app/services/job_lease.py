"""Execution ownership, heartbeat and recovery of abandoned jobs."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from contextvars import ContextVar
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select, text, update

from app.db import session_scope
from app.errors import ServiceUnavailableError
from app.logging import get_logger
from app.models.gis_layer import GisFeature
from app.models.operations import Job

logger = get_logger(__name__)
GIS_RECOVERY_CHUNK_SIZE = 1000
_active: ContextVar[list[tuple[threading.Event, threading.Thread]] | None] = ContextVar(
    "job_heartbeats", default=None
)


_owners: ContextVar[dict[int, str] | None] = ContextVar("job_owners", default=None)


def current_token(job_id: int) -> str | None:
    return (_owners.get() or {}).get(job_id)


class LeaseLostError(Exception):
    """An expired/replaced worker must roll back all pending work."""


def renew(job_id: int, token: str) -> bool:
    from app.db import get_session_factory
    from app.services.job_service import _now

    with get_session_factory()() as db:
        db.execute(text("SET LOCAL lock_timeout = '1s'"))
        db.execute(text("SET LOCAL statement_timeout = '2s'"))
        now = _now()
        result = db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == "running",
                Job.execution_token == token,
                Job.lease_expires_at > now,
            )
            .values(heartbeat_at=now, lease_expires_at=now + timedelta(seconds=120))
        )
        db.commit()
        return bool(getattr(result, "rowcount", 0))


def start_heartbeat(job_id: int, token: str) -> None:
    owners = _owners.get()
    if owners is not None:
        owners[job_id] = token
    active = _active.get()
    if active is None:
        return
    stopped = threading.Event()

    def beat() -> None:
        while not stopped.wait(20):
            try:
                if not renew(job_id, token):
                    return
            except Exception:
                logger.warning("job heartbeat failed", extra={"extra_fields": {"job_id": job_id}})

    thread = threading.Thread(target=beat, daemon=True)
    active.append((stopped, thread))
    thread.start()


def execution[**P](fn: Callable[P, Any]) -> Callable[P, Any]:
    """Bound heartbeat lifetime to a task/CLI call, including exception paths."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
        active: list[tuple[threading.Event, threading.Thread]] = []
        context = _active.set(active)
        owner_context = _owners.set({})
        try:
            return fn(*args, **kwargs)
        except ServiceUnavailableError as exc:
            if args and hasattr(args[0], "retry"):
                raise args[0].retry(exc=exc, countdown=30, max_retries=None) from exc
            raise
        finally:
            for stopped, _ in active:
                stopped.set()
            for _, thread in active:
                thread.join(timeout=3)
            _active.reset(context)
            _owners.reset(owner_context)

    return wrapper


def recover_expired() -> None:
    """Invalidate ownership first; retry related-state cleanup without holding the Job lock."""
    from app.services import job_service

    with session_scope() as db:
        expired = list(
            db.scalars(
                select(Job)
                .where(
                    Job.status == "running",
                    Job.lease_expires_at <= job_service._now(),
                )
                .with_for_update(skip_locked=True)
                .limit(100)
            )
        )
        for job in expired:
            job.status = "failed"
            job.error_code = "WORKER_LOST"
            job.error_message = "処理の実行期限が切れました。再実行してください。"
            job.step = None
            job.finished_at = job_service._now()
            job.recovery_pending = True
    with session_scope() as db:
        ids = list(db.scalars(select(Job.id).where(Job.recovery_pending.is_(True)).limit(100)))
    for job_id in ids:
        try:
            _recover_job(job_id)
        except Exception:
            logger.warning(
                "job recovery cleanup will retry", extra={"extra_fields": {"job_id": job_id}}
            )


def _recover_job(job_id: int) -> None:
    from app.services import job_service

    # Release application state first. A failed/slow DELETE must not roll this back.
    with session_scope() as db:
        db.execute(text("SET LOCAL lock_timeout = '500ms'"))
        db.execute(text("SET LOCAL statement_timeout = '2s'"))
        pending = db.scalar(select(Job).where(Job.id == job_id).with_for_update(skip_locked=True))
        if pending is None or not pending.recovery_pending:
            return
        job_service._release_queued_import(db, pending)
        batch_id = pending.params.get("batch_id") if pending.type == "IMPORT_GIS_LAYER" else None
        if not batch_id:
            pending.recovery_pending = False
            return

    # At most one bounded chunk per sweep/job. Committed chunks survive later failures.
    with session_scope() as db:
        db.execute(text("SET LOCAL lock_timeout = '500ms'"))
        db.execute(text("SET LOCAL statement_timeout = '2s'"))
        pending = db.scalar(select(Job).where(Job.id == job_id).with_for_update(skip_locked=True))
        if pending is None or not pending.recovery_pending:
            return
        # id を先に確定させてから消す。`DELETE ... WHERE id IN (SELECT ... LIMIT n
        # FOR UPDATE SKIP LOCKED)` の1文にすると、計画によっては副問い合わせが
        # 再評価され、自分が消した行を飛ばして次の行を拾い、n 行を超えて消して
        # しまう（大きな batch では statement_timeout に掛かり回収が永久に進まない）。
        chunk_ids = list(
            db.scalars(
                select(GisFeature.id)
                .where(GisFeature.import_batch_id == batch_id)
                .order_by(GisFeature.id)
                .limit(GIS_RECOVERY_CHUNK_SIZE)
                .with_for_update(skip_locked=True)
            )
        )
        if chunk_ids:
            db.execute(delete(GisFeature).where(GisFeature.id.in_(chunk_ids)))
        # Include locked rows: skipping one must not incorrectly mark recovery complete.
        remaining = db.scalar(
            select(GisFeature.id).where(GisFeature.import_batch_id == batch_id).limit(1)
        )
        pending.recovery_pending = remaining is not None
