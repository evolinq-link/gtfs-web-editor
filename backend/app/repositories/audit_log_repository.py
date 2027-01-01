"""audit_logs のクエリ（複数事業者対応 / 設計書 E-11）。"""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models.operations import AuditLog
from app.repositories.pagination import Page, paginate


def list_by_project(
    session: Session,
    *,
    project_id: int,
    dataset_id: int | None = None,
    page: int,
    page_size: int,
) -> Page[AuditLog]:
    statement: Select[tuple[AuditLog]] = select(AuditLog).where(AuditLog.project_id == project_id)
    if dataset_id is not None:
        statement = statement.where(AuditLog.dataset_id == dataset_id)
    statement = statement.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())

    return paginate(session, statement, page=page, page_size=page_size, count=True)
