"""`app/security/project_scope.py` の単体テスト（複数事業者対応 / 設計書 E-11）。

HTTP を経由せず、`can_access_project` / `has_project_permission` を直接叩く。
ルーター経由の統合的な確認は `tests/test_multi_tenant_isolation.py` で行う。
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.models.project import Project
from app.security.permissions import Permission
from app.security.project_scope import (
    PROJECT_SCOPED_PERMISSIONS,
    bulk_project_permission_flags,
    can_access_project,
    can_access_project_data,
    has_project_permission,
    project_permission_flags,
)
from tests.conftest import requires_db
from tests.factories import make_project, make_project_member, make_user

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    return make_project(db_session, name="project_scope テスト")


def test_system_admin_can_access_any_project_metadata_but_not_data(
    db_session: Session, project: Project
) -> None:
    """システム管理者は Project のメタデータは見られるが、メンバーでなければ
    データ本体にはアクセスできず、Project 内権限も得られない。"""
    admin = make_user(
        db_session,
        username="sysadmin_scope",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()

    assert can_access_project(db_session, user=admin, project_id=project.id) is True
    assert can_access_project_data(db_session, user=admin, project_id=project.id) is False
    for permission in PROJECT_SCOPED_PERMISSIONS:
        assert not has_project_permission(
            db_session, user=admin, project_id=project.id, permission=permission
        )


def test_system_admin_member_can_access_data_and_permissions(
    db_session: Session, project: Project
) -> None:
    admin = make_user(
        db_session,
        username="sysadmin_member_scope",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    make_project_member(db_session, project=project, user=admin, role="viewer")
    db_session.commit()

    assert can_access_project_data(db_session, user=admin, project_id=project.id) is True
    for permission in PROJECT_SCOPED_PERMISSIONS:
        assert has_project_permission(
            db_session, user=admin, project_id=project.id, permission=permission
        )


def test_system_admin_permission_still_follows_global_role(
    db_session: Session, project: Project
) -> None:
    """システム管理者でも、グローバル role が viewer なら編集系は false。

    「全事業者を閲覧できるが編集はしない監査担当」を表現できることの確認。
    """
    auditor = make_user(db_session, username="auditor_scope", role="viewer", is_system_admin=True)
    db_session.commit()

    assert can_access_project(db_session, user=auditor, project_id=project.id) is True
    assert (
        has_project_permission(
            db_session, user=auditor, project_id=project.id, permission=Permission.EDIT_GTFS
        )
        is False
    )


def test_non_member_is_denied(db_session: Session, project: Project) -> None:
    """所属していないユーザーは、存在確認にも権限確認にも通らない。"""
    outsider = make_user(db_session, username="outsider_scope", is_system_admin=False)
    db_session.commit()

    assert can_access_project(db_session, user=outsider, project_id=project.id) is False
    assert (
        has_project_permission(
            db_session, user=outsider, project_id=project.id, permission=Permission.EDIT_GTFS
        )
        is False
    )


def test_owner_gets_all_project_scoped_permissions(db_session: Session, project: Project) -> None:
    """`owner` は Project 内で完結する権限をすべて持つが、グローバル権限は無い。"""
    user = make_user(db_session, username="owner_scope", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="owner")
    db_session.commit()

    assert can_access_project(db_session, user=user, project_id=project.id) is True
    for permission in PROJECT_SCOPED_PERMISSIONS:
        assert has_project_permission(
            db_session, user=user, project_id=project.id, permission=permission
        )

    # MANAGE_USERS 等（Project に属さない権限）は owner でも取れない
    assert (
        has_project_permission(
            db_session, user=user, project_id=project.id, permission=Permission.MANAGE_USERS
        )
        is False
    )


def test_editor_cannot_manage_datasets(db_session: Session, project: Project) -> None:
    """`editor` は EDIT_GTFS は持つが MANAGE_DATASETS は持たない
    （グローバルの editor と同じ配分）。
    """
    user = make_user(db_session, username="editor_scope", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="editor")
    db_session.commit()

    assert (
        has_project_permission(
            db_session, user=user, project_id=project.id, permission=Permission.EDIT_GTFS
        )
        is True
    )
    assert (
        has_project_permission(
            db_session, user=user, project_id=project.id, permission=Permission.MANAGE_DATASETS
        )
        is False
    )


def test_viewer_has_no_project_scoped_permissions(db_session: Session, project: Project) -> None:
    """`viewer` は Project を見られるが、何も変更できない。"""
    user = make_user(db_session, username="viewer_scope", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="viewer")
    db_session.commit()

    assert can_access_project(db_session, user=user, project_id=project.id) is True
    for permission in PROJECT_SCOPED_PERMISSIONS:
        assert not has_project_permission(
            db_session, user=user, project_id=project.id, permission=permission
        )


def test_membership_is_scoped_to_its_own_project(db_session: Session) -> None:
    """Project A の owner は Project B には所属していない扱いになる。"""
    project_a = make_project(db_session, name="project_scope A")
    project_b = make_project(db_session, name="project_scope B")
    user = make_user(db_session, username="scoped_to_a", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project_a, user=user, role="owner")
    db_session.commit()

    assert can_access_project(db_session, user=user, project_id=project_a.id) is True
    assert can_access_project(db_session, user=user, project_id=project_b.id) is False


# -----------------------------------------------------------------------------
# project_permission_flags / bulk_project_permission_flags
#
# `usePermission()`（フロントのグローバル権限フラグ）は Project 内ロールを
# 反映しない。`ProjectRead`/`DatasetRead` に載るこのフラグがフロントの唯一の
# 判断材料になるため、値そのものを直接検証する。
# -----------------------------------------------------------------------------
def test_permission_flags_for_owner_grant_all_project_scoped_permissions(
    db_session: Session, project: Project
) -> None:
    user = make_user(db_session, username="flags_owner", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="owner")
    db_session.commit()

    flags = project_permission_flags(db_session, user=user, project_id=project.id)
    assert all(flags.values())
    assert set(flags) == {permission.value for permission in PROJECT_SCOPED_PERMISSIONS}


def test_permission_flags_for_editor_exclude_manage_datasets(
    db_session: Session, project: Project
) -> None:
    user = make_user(db_session, username="flags_editor", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="editor")
    db_session.commit()

    flags = project_permission_flags(db_session, user=user, project_id=project.id)
    assert flags["edit_gtfs"] is True
    assert flags["manage_datasets"] is False


def test_permission_flags_for_viewer_are_all_false(db_session: Session, project: Project) -> None:
    user = make_user(db_session, username="flags_viewer", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="viewer")
    db_session.commit()

    flags = project_permission_flags(db_session, user=user, project_id=project.id)
    assert not any(flags.values())


def test_permission_flags_for_non_member_are_all_false(
    db_session: Session, project: Project
) -> None:
    outsider = make_user(db_session, username="flags_outsider", is_system_admin=False)
    db_session.commit()

    flags = project_permission_flags(db_session, user=outsider, project_id=project.id)
    assert not any(flags.values())


def test_permission_flags_for_system_admin_follow_global_role(
    db_session: Session, project: Project
) -> None:
    """システム管理者はメンバーである Project でグローバル role なりの権限を得る。
    メンバーでない Project では権限を一切得ない。"""
    admin = make_user(
        db_session,
        username="flags_admin",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    auditor = make_user(
        db_session,
        username="flags_auditor",
        role="viewer",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()

    assert not any(project_permission_flags(db_session, user=admin, project_id=project.id).values())

    make_project_member(db_session, project=project, user=admin, role="viewer")
    make_project_member(db_session, project=project, user=auditor, role="viewer")
    db_session.commit()

    admin_flags = project_permission_flags(db_session, user=admin, project_id=project.id)
    assert all(admin_flags.values())

    auditor_flags = project_permission_flags(db_session, user=auditor, project_id=project.id)
    assert not any(auditor_flags.values())


def test_bulk_permission_flags_matches_single_calls_across_projects(
    db_session: Session,
) -> None:
    """Project ごとに違う役割を持つユーザーで、一括版が単発版と一致すること。"""
    project_owner = make_project(db_session, name="bulk_flags owner-project")
    project_viewer = make_project(db_session, name="bulk_flags viewer-project")
    project_none = make_project(db_session, name="bulk_flags no-membership")
    user = make_user(db_session, username="bulk_flags_user", is_system_admin=False)
    db_session.commit()
    make_project_member(db_session, project=project_owner, user=user, role="owner")
    make_project_member(db_session, project=project_viewer, user=user, role="viewer")
    db_session.commit()

    bulk = bulk_project_permission_flags(
        db_session,
        user=user,
        project_ids=[project_owner.id, project_viewer.id, project_none.id],
    )

    assert bulk[project_owner.id] == project_permission_flags(
        db_session, user=user, project_id=project_owner.id
    )
    assert bulk[project_viewer.id] == project_permission_flags(
        db_session, user=user, project_id=project_viewer.id
    )
    assert bulk[project_none.id] == project_permission_flags(
        db_session, user=user, project_id=project_none.id
    )
    assert all(bulk[project_owner.id].values())
    assert not any(bulk[project_viewer.id].values())
    assert not any(bulk[project_none.id].values())


def test_bulk_permission_flags_for_system_admin_follow_global_role(
    db_session: Session, project: Project
) -> None:
    admin = make_user(
        db_session,
        username="bulk_flags_admin",
        role="admin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()

    bulk = bulk_project_permission_flags(db_session, user=admin, project_ids=[project.id])
    assert not any(bulk[project.id].values())

    make_project_member(db_session, project=project, user=admin, role="viewer")
    db_session.commit()
    bulk = bulk_project_permission_flags(db_session, user=admin, project_ids=[project.id])
    assert all(bulk[project.id].values())


def test_system_admin_keeps_project_role_permissions(db_session: Session, project: Project) -> None:
    """フラグを付けても、所属先での役割は失わない（グローバル権限との和）。

    サインアップした利用者（グローバル role は viewer、自分の Project の owner）に
    システム管理者フラグを付けたら、自分の Project で編集できなくなっていた。
    """
    other = make_project(db_session, name="project_scope 所属していない")
    db_session.commit()
    user = make_user(
        db_session,
        username="flagged_owner",
        role="viewer",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()
    make_project_member(db_session, project=project, user=user, role="owner")
    db_session.commit()

    assert has_project_permission(
        db_session, user=user, project_id=project.id, permission=Permission.EDIT_GTFS
    )
    assert all(project_permission_flags(db_session, user=user, project_id=project.id).values())
    # 所属していない Project はグローバル role（viewer）のまま
    assert not has_project_permission(
        db_session, user=user, project_id=other.id, permission=Permission.EDIT_GTFS
    )
    assert not any(project_permission_flags(db_session, user=user, project_id=other.id).values())

    bulk = bulk_project_permission_flags(db_session, user=user, project_ids=[project.id, other.id])
    assert bulk[project.id] == project_permission_flags(
        db_session, user=user, project_id=project.id
    )
    assert bulk[other.id] == project_permission_flags(db_session, user=user, project_id=other.id)


def test_bulk_permission_flags_empty_ids_returns_empty_dict(
    db_session: Session, project: Project
) -> None:
    user = make_user(db_session, username="bulk_flags_empty", is_system_admin=False)
    db_session.commit()

    assert bulk_project_permission_flags(db_session, user=user, project_ids=[]) == {}
