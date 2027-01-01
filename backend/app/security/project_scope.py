"""Project 単位のアクセス制御（複数事業者対応 / 設計書 E-11）。

`app/security/permissions.py` の Role → Permission 判定はグローバル(システム
管理者)向けのままにし、ここでは「特定の Project の中で、このユーザーは
何ができるか」だけを扱う。

**呼び出し方はここでは決めない。** `dataset_id`/`project_id` からこの2関数を
呼ぶ経路は `app/api/deps.py` の `require_dataset_access` / `require_dataset_permission`
/ `require_project_access` / `require_project_permission` に一本化する
（ルーターや Service が `session.get(Dataset/Project, ...)` を直接呼んで
ここを迂回しないように、`tests/test_authorization_boundary.py` で機械的に
検証する）。
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.models.dataset import Dataset
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User
from app.security.permissions import Permission, Role, has_permission, permissions_for
from app.services import dataset_service, project_service

# Project の中で完結する権限だけを対象にする。MANAGE_USERS / MANAGE_PROJECTS /
# MANAGE_SETTINGS はどの Project にも属さない、システム管理者専用の操作なので
# 意図的に含めない。
PROJECT_SCOPED_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        Permission.MANAGE_DATASETS,
        Permission.EDIT_GTFS,
        Permission.IMPORT,
        Permission.EXPORT,
        Permission.APPLY_DIFF,
        Permission.USE_ROUTING,
        Permission.MANAGE_REALTIME,
        Permission.VIEW_AUDIT,
    }
)

# project_members.role はグローバルな User.role とは別の語彙（owner/editor/
# viewer）を使う（`admin` という文字列を使わない理由は project_member.py
# 参照）。権限を求めるときだけ、ここで既存の ROLE_PERMISSIONS に読み替える。
_PROJECT_ROLE_TO_GLOBAL_ROLE: dict[str, Role] = {
    "owner": Role.ADMIN,
    "editor": Role.EDITOR,
    "viewer": Role.VIEWER,
}


def _member_role(session: Session, *, user_id: int, project_id: int) -> str | None:
    return session.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
        )
    )


def _is_member(session: Session, *, user_id: int, project_id: int) -> bool:
    return (
        session.execute(
            select(ProjectMember.id)
            .where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
            .limit(1)
        ).first()
        is not None
    )


def can_access_project(session: Session, *, user: User, project_id: int) -> bool:
    """この Project の存在を利用者に見せてよいか（Project のメタデータ・メンバー管理用）。

    システム管理者は Project 一覧・名前・メンバー管理のために無条件に true。
    ただし **Dataset などのデータ本体へのアクセスは `can_access_project_data` を使う**
    （システム管理者も Project のメンバーでなければデータを見られない）。
    """
    if user.is_system_admin:
        return True
    return _is_member(session, user_id=user.id, project_id=project_id)


def can_access_project_data(session: Session, *, user: User, project_id: int) -> bool:
    """この Project のデータ本体（Dataset / GTFS / Job / 差分 / 監査ログ等）に
    アクセスしてよいか。

    システム管理者であっても Project のメンバーであることを要求する。
    """
    return _is_member(session, user_id=user.id, project_id=project_id)


def has_project_permission(
    session: Session, *, user: User, project_id: int, permission: Permission
) -> bool:
    """呼ぶ前に `can_access_project` を満たしていること（存在を教えないため）。

    **システム管理者も Project のメンバーである場合に限り、グローバルな権限と
    Project 内ロールの和を持つ。** メンバーでなければ、システム管理者でも
    Project 内の権限は一切得ない。フラグは所属先での役割を奪うものではない
    （閲覧者 + owner の利用者にフラグを付けたら、自分の Project で編集できなく
    なった、を起こさない）。
    """
    role = _member_role(session, user_id=user.id, project_id=project_id)
    if role is None:
        return False

    if user.is_system_admin and has_permission(user.role, permission):
        return True

    global_role = _PROJECT_ROLE_TO_GLOBAL_ROLE[role]
    return permission in (permissions_for(global_role) & PROJECT_SCOPED_PERMISSIONS)


def get_accessible_dataset(session: Session, dataset_id: int, *, user: User) -> Dataset:
    """Dataset を取得し、テナントの所属も確認する（プレーン関数版）。

    `app/api/deps.py` の `require_dataset_access` はこれを 1 つの `dataset_id`
    パスパラメータへ結びつけた依存関係にすぎない。1 リクエストで複数の
    Dataset を同時に扱うエンドポイント（例: `dataset_diff.py` の比較 API、
    `dataset_id` と `other_dataset_id` の両方を検証する必要がある）では、
    依存関係の仕組みに乗らないので、こちらを直接呼ぶ。
    """
    dataset = dataset_service.get_dataset(session, dataset_id)
    if not can_access_project_data(session, user=user, project_id=dataset.project_id):
        raise NotFoundError("Dataset が見つかりません。")
    return dataset


def get_accessible_project(session: Session, project_id: int, *, user: User) -> Project:
    """Project 版の `get_accessible_dataset`。"""
    project = project_service.get_project(session, project_id)
    if not can_access_project(session, user=user, project_id=project.id):
        raise NotFoundError("Project が見つかりません。")
    return project


def _flags_from_global_role(role: str) -> dict[str, bool]:
    granted = permissions_for(role) & PROJECT_SCOPED_PERMISSIONS
    return {permission.value: (permission in granted) for permission in PROJECT_SCOPED_PERMISSIONS}


def _merge_flags(*flag_sets: dict[str, bool]) -> dict[str, bool]:
    """どれかで許されていれば許す（システム管理者のグローバル権限 + Project 内ロール）。"""
    return {key: any(flags[key] for flags in flag_sets) for key in flag_sets[0]}


_NO_PERMISSIONS_FLAGS: dict[str, bool] = {
    permission.value: False for permission in PROJECT_SCOPED_PERMISSIONS
}


def project_permission_flags(session: Session, *, user: User, project_id: int) -> dict[str, bool]:
    """この Project の中で、このユーザーが実際に何をできるかのフラグ集合。

    **フロントエンドの `GET /api/auth/me` が返すグローバルな権限フラグは、
    ここでは使えない。** それは `user.role` だけを見ており、Project 内ロール
    （owner/editor/viewer）を反映しない。システム管理者ではない Project
    メンバーは、グローバル権限フラグが全て false になる（グローバル role は
    "viewer" 固定が基本のため）にもかかわらず、実際には自分の Project の中で
    Dataset の作成・GTFS 編集ができる、というズレが起きる。`ProjectRead` /
    `DatasetRead` にこの値を載せ、フロントの判定をこちらへ差し替える
    （設計書 E-11）。
    """
    role = _member_role(session, user_id=user.id, project_id=project_id)
    member_flags = (
        dict(_NO_PERMISSIONS_FLAGS)
        if role is None
        else _flags_from_global_role(_PROJECT_ROLE_TO_GLOBAL_ROLE[role].value)
    )
    if user.is_system_admin and role is not None:
        # グローバル権限と Project 内ロールの和（`has_project_permission` 参照）
        return _merge_flags(_flags_from_global_role(user.role), member_flags)
    return member_flags


def bulk_project_permission_flags(
    session: Session, *, user: User, project_ids: Iterable[int]
) -> dict[int, dict[str, bool]]:
    """`project_permission_flags` の複数 Project 版(一覧 API 用)。

    行ごとに `project_permission_flags` を呼ぶと Project 数だけ SELECT が
    発生する(N+1)。所属行を 1 回の IN 句で取ってから Python 側で組み立てる。
    """
    ids = list(dict.fromkeys(project_ids))
    if not ids:
        return {}

    # **`.all()` を挟んでから `dict()` に渡す。** `Result` は `.keys()` を
    # 持つため、`dict(result)` へ直接渡すとマッピング扱いされ、
    # `result[key]` を試みて `TypeError: not subscriptable` になる。
    rows = (
        session.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.project_id.in_(ids), ProjectMember.user_id == user.id
            )
        )
        .tuples()
        .all()
    )
    roles: dict[int, str] = dict(rows)

    # システム管理者はグローバル権限と Project 内ロールの和（`has_project_permission` 参照）
    global_flags = _flags_from_global_role(user.role) if user.is_system_admin else None

    flags_by_role: dict[str, dict[str, bool]] = {}
    result: dict[int, dict[str, bool]] = {}
    for project_id in ids:
        role = roles.get(project_id)
        if role is None:
            member_flags = dict(_NO_PERMISSIONS_FLAGS)
        else:
            if role not in flags_by_role:
                flags_by_role[role] = _flags_from_global_role(
                    _PROJECT_ROLE_TO_GLOBAL_ROLE[role].value
                )
            member_flags = flags_by_role[role]
        result[project_id] = (
            _merge_flags(global_flags, member_flags)
            if global_flags is not None and role is not None
            else member_flags
        )
    return result


__all__ = [
    "PROJECT_SCOPED_PERMISSIONS",
    "bulk_project_permission_flags",
    "can_access_project",
    "can_access_project_data",
    "get_accessible_dataset",
    "get_accessible_project",
    "has_project_permission",
    "project_permission_flags",
]
