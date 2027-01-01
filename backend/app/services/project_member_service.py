"""Project メンバー管理（複数事業者対応 / 設計書 E-11）。

**誰がこの Project にアクセスできるかを決める唯一の場所。** ここで作った
`project_members` 行を `app/security/project_scope.py` が読む。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.models.project import Project
from app.models.project_member import PROJECT_ROLES, ProjectMember
from app.models.user import User
from app.repositories import project_member_repository, user_repository
from app.services import audit_service
from app.services.optimistic_lock import check_version


def list_members(session: Session, project: Project) -> list[ProjectMember]:
    return project_member_repository.list_by_project(session, project.id)


def add_member(
    session: Session, project: Project, *, user_id: int, role: str, actor: User | None = None
) -> ProjectMember:
    if role not in PROJECT_ROLES:
        raise ValidationError(
            f"role は {', '.join(PROJECT_ROLES)} のいずれかにしてください。",
            details={"field": "role", "value": role},
        )

    target = user_repository.get_by_id(session, user_id)
    if target is None:
        raise NotFoundError("ユーザーが見つかりません。", details={"user_id": user_id})

    existing = project_member_repository.get_by_project_and_user(
        session, project_id=project.id, user_id=user_id
    )
    if existing is not None:
        raise ConflictError(
            f"{target.username} は既にこの Project のメンバーです。",
            code="DUPLICATE_PROJECT_MEMBER",
            details={"member_id": existing.id, "role": existing.role},
        )

    member = ProjectMember(
        project_id=project.id,
        user_id=user_id,
        role=role,
        created_by=actor.id if actor else None,
        updated_by=actor.id if actor else None,
    )
    project_member_repository.add(session, member)

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        project_id=project.id,
        entity_type="project_members",
        entity_id=member.id,
        summary=f"{target.username} を {role} として追加",
    )
    session.flush()
    return member


def _get_member_in_project(session: Session, project: Project, member_id: int) -> ProjectMember:
    member = project_member_repository.get_by_id(session, member_id)
    if member is None or member.project_id != project.id:
        raise NotFoundError("この Project にそのメンバーは見つかりません。")
    return member


def update_member_role(
    session: Session,
    project: Project,
    *,
    member_id: int,
    role: str,
    version: int,
    actor: User | None = None,
) -> ProjectMember:
    if role not in PROJECT_ROLES:
        raise ValidationError(
            f"role は {', '.join(PROJECT_ROLES)} のいずれかにしてください。",
            details={"field": "role", "value": role},
        )

    member = _get_member_in_project(session, project, member_id)
    check_version(
        entity=member,
        expected_version=version,
        entity_name="ProjectMember",
        current={"id": member.id, "role": member.role, "version": member.version},
    )

    before_role = member.role
    member.role = role
    if actor is not None:
        member.updated_by = actor.id
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        project_id=project.id,
        entity_type="project_members",
        entity_id=member.id,
        summary=f"役割を {before_role} → {role} に変更",
    )
    session.flush()
    return member


def remove_member(
    session: Session, project: Project, *, member_id: int, actor: User | None = None
) -> None:
    member = _get_member_in_project(session, project, member_id)
    user_id = member.user_id

    project_member_repository.delete(session, member)

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        project_id=project.id,
        entity_type="project_members",
        entity_id=member_id,
        summary=f"user_id={user_id} をメンバーから削除",
    )
    session.flush()
