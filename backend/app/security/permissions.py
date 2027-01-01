"""Role と権限の対応。API 設計 3-1 / 12章 の唯一の定義。

**フロントも Backend も Role 文字列で分岐しない。** `GET /api/auth/me` が返す
権限フラグを唯一の判断材料にする。Role が増えたとき（設計書 E-1 は将来の
`operator` を想定している）、判定箇所を探し回らずに済む。
"""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    """個々の操作権限。

    値が API 応答のキーになる。`IMPORT` の値を "import" にしているのは
    API 設計 3-1 の契約に合わせるためで、Python の予約語と衝突するのは
    メンバ名ではなく値なので問題ない。
    """

    MANAGE_USERS = "manage_users"
    MANAGE_PROJECTS = "manage_projects"
    MANAGE_DATASETS = "manage_datasets"
    EDIT_GTFS = "edit_gtfs"
    IMPORT = "import"
    EXPORT = "export"
    APPLY_DIFF = "apply_diff"
    USE_ROUTING = "use_routing"
    MANAGE_REALTIME = "manage_realtime"
    VIEW_AUDIT = "view_audit"
    MANAGE_SETTINGS = "manage_settings"


class Role(StrEnum):
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


_EDITOR_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        Permission.EDIT_GTFS,
        Permission.IMPORT,
        Permission.EXPORT,
        Permission.APPLY_DIFF,
        # 経路探索は外部エンジンへリクエストを発生させる操作であり閲覧ではない。
        # viewer に許さない理由（API 設計 12章）。
        Permission.USE_ROUTING,
        Permission.MANAGE_REALTIME,
    }
)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    # admin は全権限。列挙を書かないのは、Permission を追加したときに
    # admin への追加を忘れる事故を防ぐため。
    Role.ADMIN: frozenset(Permission),
    Role.EDITOR: _EDITOR_PERMISSIONS,
    # viewer は閲覧のみ。閲覧は「認証済みであること」で表現し、
    # 個別の権限フラグを持たせない。
    Role.VIEWER: frozenset(),
}


def permissions_for(role: str) -> frozenset[Permission]:
    """Role に対応する権限集合。未知の Role は権限なしとして扱う。

    DB の CHECK 制約で Role は 3 種に限られているが、Migration 途中や
    手作業で不正な値が入った場合に「全権限」へフォールバックしないことが重要。
    """
    try:
        return ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return frozenset()


def has_permission(role: str, permission: Permission) -> bool:
    return permission in permissions_for(role)


def permission_map(role: str) -> dict[str, bool]:
    """API 応答用。全権限について true / false を返す。

    保持している権限だけを返す設計にしないのは、フロントが「キーが無い」と
    「false」を区別する必要をなくすためである。
    """
    granted = permissions_for(role)
    return {permission.value: (permission in granted) for permission in Permission}
