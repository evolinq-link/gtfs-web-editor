"""audit_logs のクエリ（複数事業者対応 / 設計書 E-11）。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models.operations import AuditLog
from app.repositories.pagination import Page, paginate

# 監査ログの期間指定は画面の利用者と同じ日本時間の日付で解釈する。
_JST = timezone(timedelta(hours=9))


def list_by_project(
    session: Session,
    *,
    project_id: int,
    dataset_id: int | None = None,
    action: str | None = None,
    user_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int,
    page_size: int,
) -> Page[AuditLog]:
    statement: Select[tuple[AuditLog]] = select(AuditLog).where(AuditLog.project_id == project_id)
    if dataset_id is not None:
        statement = statement.where(AuditLog.dataset_id == dataset_id)
    if action:
        statement = statement.where(AuditLog.action == action)
    if user_id is not None:
        statement = statement.where(AuditLog.user_id == user_id)
    if date_from is not None:
        start = datetime.combine(date_from, time.min, tzinfo=_JST)
        statement = statement.where(AuditLog.created_at >= start)
    if date_to is not None:
        end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=_JST)
        statement = statement.where(AuditLog.created_at < end)
    statement = statement.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())

    return paginate(session, statement, page=page, page_size=page_size, count=True)
