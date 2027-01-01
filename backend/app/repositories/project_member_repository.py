"""project_members のクエリ（複数事業者対応 / 設計書 E-11）。

Repository はクエリだけを持ち、業務判断をしない（要件51-7）。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.project_member import ProjectMember


def list_by_project(session: Session, project_id: int) -> list[ProjectMember]:
    statement = (
        select(ProjectMember)
        .where(ProjectMember.project_id == project_id)
        .options(joinedload(ProjectMember.user))
        .order_by(ProjectMember.created_at)
    )
    return list(session.scalars(statement).unique())


def get_by_id(session: Session, member_id: int) -> ProjectMember | None:
    return session.get(ProjectMember, member_id)


def get_by_project_and_user(
    session: Session, *, project_id: int, user_id: int
) -> ProjectMember | None:
    statement = select(ProjectMember).where(
        ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
    )
    return session.scalars(statement).one_or_none()


def bulk_owner_user_ids(session: Session, user_ids: list[int]) -> set[int]:
    """与えた user_id のうち、いずれかの Project で owner の者の集合。

    ユーザー管理一覧の表示用（`user_service.list_users` 参照）。行ごとに
    問い合わせると N+1 になるため、1 回の IN 句でまとめて引く
    （`project_scope.bulk_project_permission_flags` と同じ考え方）。
    """
    if not user_ids:
        return set()
    statement = select(ProjectMember.user_id).where(
        ProjectMember.role == "owner", ProjectMember.user_id.in_(user_ids)
    )
    return set(session.execute(statement).scalars().all())


def add(session: Session, member: ProjectMember) -> ProjectMember:
    session.add(member)
    session.flush()
    return member


def delete(session: Session, member: ProjectMember) -> None:
    session.delete(member)
