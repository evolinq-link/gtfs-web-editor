"""FastAPI の依存性。認証と認可をここに集約する。

Router には `Depends(require_permission(...))` の宣言だけを書き、判定ロジックを
持たせない（要件51-7）。権限チェックが 1 箇所に集まっていることが、
Permission Test（要件43）で網羅を保証できる前提になる。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.errors import ForbiddenError, MfaEnrollmentRequiredError
from app.logging import user_id_var
from app.models.dataset import Dataset
from app.models.project import Project
from app.models.user import User, UserSession
from app.security import plan_features, project_scope
from app.security.permissions import Permission, has_permission
from app.security.plan_features import PlanFeature

# **応答を返す前にコミットする（`scope="function"`）。** FastAPI の既定では
# yield 依存の後処理が応答の送信後に走るため、(1) ログイン直後の `/api/auth/me`
# がコミット前のセッションを探して 401 になる、(2) コミットに失敗しても利用者に
# は 200 が返る、が起きる。
DbSession = Annotated[Session, Depends(get_db, scope="function")]


@dataclass(frozen=True, slots=True)
class AuthContext:
    """認証済みリクエストの文脈。

    User だけでなく UserSession も持つ。パスワード変更時に「今使っている
    セッションだけ残す」ために現在のセッション ID が必要になる。
    """

    user: User
    session: UserSession


def _is_trusted_proxy(peer: str | None, trusted: list[str]) -> bool:
    """直接接続してきた相手（TCP のピア）が信頼するリバースプロキシかどうか。"""
    if peer is None or not trusted:
        return False
    try:
        peer_ip = ip_address(peer)
    except ValueError:
        return False
    for entry in trusted:
        try:
            network = ip_network(entry, strict=False)
        except ValueError:
            continue
        if peer_ip in network:
            return True
    return False


def get_client_ip(request: Request) -> str | None:
    """クライアント IP。IP として解釈できなければ None。

    **`X-Forwarded-For` は信頼するリバースプロキシ経由のときだけ採用する**
    （`settings.trusted_proxies`）。ここを無条件に信じると、直接叩いてくる
    クライアントがヘッダを自分で書けてしまい、ログインのレート制限（IP +
    username 単位）を任意の値へ変えて回避できる。信頼できないときは、直接
    接続してきた相手（`request.client.host`）をそのまま使う。

    信頼するプロキシ経由のときは、ヘッダの**末尾**（プロキシ自身が追記した値）
    を使う。先頭はクライアントが自由に書ける値であり、プロキシが上書きせず
    追記するだけの構成だと、先頭を信じるのは無条件に信じるのと同じ穴になる
    （1 段のプロキシを前提とする — 複数段のリバースプロキシ構成では対応しない）。

    **必ず妥当性を検証する。** この値は `user_sessions.ip_address`（INET 型）へ
    入るため、検証せずに渡すと `X-Forwarded-For: garbage` を送るだけで
    ログインを 500 にできてしまう。クライアントが自由に設定できるヘッダを
    そのまま DB の型付き列へ流してはいけない。
    """
    peer = request.client.host if request.client is not None else None
    trusted = get_settings().trusted_proxies

    candidates: list[str] = []
    if _is_trusted_proxy(peer, trusted) and (forwarded := request.headers.get("x-forwarded-for")):
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            candidates.append(parts[-1])
    if peer is not None:
        candidates.append(peer)

    for candidate in candidates:
        # IPv6 のブラケット表記（[::1]）を剥がす
        cleaned = candidate.strip().strip("[]")
        try:
            return str(ip_address(cleaned))
        except ValueError:
            continue

    return None


# MFA 未設定の管理者・編集者でも通すパス。ここに無い認証済み API は
# `MFA_ENROLLMENT_REQUIRED` で止める。ログイン自体は止めないので、本人は
# /account/mfa から登録できる（設定画面が /api/auth/me を読むため許可する）。
_MFA_ENROLLMENT_ALLOWED_PATHS = frozenset(
    {
        "/api/auth/me",
        "/api/auth/logout",
        "/api/auth/mfa/setup",
        "/api/auth/mfa/confirm",
        "/api/auth/mfa/disable",
        "/api/auth/mfa/trust/revoke-all",
    }
)


def _mfa_enrollment_allowed(path: str) -> bool:
    # 前方一致にしない。`/api/auth/mfa/../../projects` のようなパスで
    # 判定をすり抜けないよう、既知のエンドポイントだけを許可する。
    return path in _MFA_ENROLLMENT_ALLOWED_PATHS


def get_auth_context(request: Request, db: DbSession) -> AuthContext:
    """認証必須の依存性。未認証なら 401。"""
    from app.services import auth_service

    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)

    user, user_session = auth_service.resolve_session(db, token)

    # 以降のログに user_id が自動で載る（要件39）
    user_id_var.set(user.id)

    # 管理者・編集者の MFA 必須化。ログインは許可し、MFA 設定に必要な
    # パスだけ通す。設定完了後は通常どおり全 API が使える。
    if (
        user.role in settings.mfa_required_roles
        and not user.mfa_enabled
        and not _mfa_enrollment_allowed(request.url.path)
    ):
        raise MfaEnrollmentRequiredError()

    return AuthContext(user=user, session=user_session)


CurrentAuth = Annotated[AuthContext, Depends(get_auth_context)]


def require_permission(permission: Permission) -> Callable[[AuthContext], AuthContext]:
    """指定した権限を要求する依存性を作る。

    使い方:
        @router.post("", dependencies=[Depends(require_permission(Permission.MANAGE_PROJECTS))])

    あるいは AuthContext が必要なら:
        auth: Annotated[AuthContext, Depends(require_permission(Permission.EDIT_GTFS))]
    """

    def dependency(auth: CurrentAuth) -> AuthContext:
        if not has_permission(auth.user.role, permission):
            raise ForbiddenError(
                "この操作を行う権限がありません。",
                details={"required_permission": permission.value, "role": auth.user.role},
            )
        return auth

    return dependency


# よく使う組み合わせのショートカット。Router 側の記述を短く保つ。
RequireManageUsers = Annotated[AuthContext, Depends(require_permission(Permission.MANAGE_USERS))]
RequireManageProjects = Annotated[
    AuthContext, Depends(require_permission(Permission.MANAGE_PROJECTS))
]
RequireManageDatasets = Annotated[
    AuthContext, Depends(require_permission(Permission.MANAGE_DATASETS))
]
RequireEditGtfs = Annotated[AuthContext, Depends(require_permission(Permission.EDIT_GTFS))]
RequireImport = Annotated[AuthContext, Depends(require_permission(Permission.IMPORT))]
RequireExport = Annotated[AuthContext, Depends(require_permission(Permission.EXPORT))]
# 差分の適用は複数行を書き換える操作（要件25）。編集と同じ扱いにする
RequireApplyDiff = Annotated[AuthContext, Depends(require_permission(Permission.APPLY_DIFF))]
# 経路探索は外部エンジンへリクエストを発生させる操作なので閲覧ではない
# （API 設計 12章）。viewer には許さない。
RequireUseRouting = Annotated[AuthContext, Depends(require_permission(Permission.USE_ROUTING))]
RequireViewAudit = Annotated[AuthContext, Depends(require_permission(Permission.VIEW_AUDIT))]
RequireManageSettings = Annotated[
    AuthContext, Depends(require_permission(Permission.MANAGE_SETTINGS))
]


# =============================================================================
# Project 単位のアクセス制御（複数事業者対応 / 設計書 E-11）
# =============================================================================
#
# `require_permission` はグローバルな `user.role` しか見ない。`dataset_id`/
# `project_id` が絡む操作はそれでは判定できない（システム管理者以外のユーザーは
# Project ごとに役割が違いうる）ため、Dataset/Project 版をここへ追加する。
#
# **`get_dataset`/`get_project` をルーターや Service から直接呼ばない。**
# 必ずここの依存関係を経由させる（`tests/test_authorization_boundary.py` が
# 直接呼び出しを機械的に検出する）。


def require_dataset_access() -> Callable[[int, AuthContext, Session], Dataset]:
    """Dataset を取得しつつ、テナントの所属を確認する依存関係を作る。

    所属していない Project の Dataset は 404（存在を教えない）。権限までは
    問わない「閲覧」用 — 編集などを許すには `require_dataset_permission` を使う。
    """

    def dependency(dataset_id: int, auth: CurrentAuth, db: DbSession) -> Dataset:
        return project_scope.get_accessible_dataset(db, dataset_id, user=auth.user)

    return dependency


def require_dataset_permission(
    permission: Permission,
) -> Callable[[int, AuthContext, Session], Dataset]:
    """`require_dataset_access` に加え、指定した権限も要求する依存関係を作る。

    **`permission` は必須の位置引数。** `require_permission` と同じ理由で、
    キーワード引数の既定値にはしない — 呼び出し側が渡し忘れても構文エラーに
    ならない書き方は、「閲覧権限だけ確認して編集権限を確認し忘れる」事故を
    防げない。
    """
    access = require_dataset_access()

    def dependency(dataset_id: int, auth: CurrentAuth, db: DbSession) -> Dataset:
        dataset = access(dataset_id, auth, db)
        if not project_scope.has_project_permission(
            db, user=auth.user, project_id=dataset.project_id, permission=permission
        ):
            raise ForbiddenError(
                "この操作を行う権限がありません。",
                details={"required_permission": permission.value},
            )
        return dataset

    return dependency


def require_dataset_plan_feature(
    feature: PlanFeature,
) -> Callable[[int, AuthContext, Session], Dataset]:
    """`require_dataset_access` に加え、料金プランでその機能が有効かも確認する。

    **役割(`require_dataset_permission`)とは独立の軸。** 役割チェックが
    必要な機能では、この依存関係とは別にもう1個スタックする
    （`RequireDatasetUseRouting` と `RequireDatasetRouteShape` を両方
    宣言する `shape-candidate`/`routing/route`/`routing/match` が実例）。
    """
    access = require_dataset_access()

    def dependency(dataset_id: int, auth: CurrentAuth, db: DbSession) -> Dataset:
        dataset = access(dataset_id, auth, db)
        project = project_scope.get_accessible_project(db, dataset.project_id, user=auth.user)
        if not plan_features.has_plan_feature(project, feature, user=auth.user):
            raise ForbiddenError(
                "この機能は Basic プラン限定です。",
                details={"required_plan_feature": feature.value},
            )
        return dataset

    return dependency


def require_project_access() -> Callable[[int, AuthContext, Session], Project]:
    """Project 版の `require_dataset_access`。"""

    def dependency(project_id: int, auth: CurrentAuth, db: DbSession) -> Project:
        return project_scope.get_accessible_project(db, project_id, user=auth.user)

    return dependency


def require_project_permission(
    permission: Permission,
) -> Callable[[int, AuthContext, Session], Project]:
    """Project 版の `require_dataset_permission`。"""
    access = require_project_access()

    def dependency(project_id: int, auth: CurrentAuth, db: DbSession) -> Project:
        project = access(project_id, auth, db)
        if not project_scope.has_project_permission(
            db, user=auth.user, project_id=project.id, permission=permission
        ):
            raise ForbiddenError(
                "この操作を行う権限がありません。",
                details={"required_permission": permission.value},
            )
        return project

    return dependency


def require_project_plan_feature(
    feature: PlanFeature,
) -> Callable[[int, AuthContext, Session], Project]:
    """Project 版の `require_dataset_plan_feature`。

    Dataset を経由しない設定 API(Project の GIS分析レイヤ設定 等)向け。
    """
    access = require_project_access()

    def dependency(project_id: int, auth: CurrentAuth, db: DbSession) -> Project:
        project = access(project_id, auth, db)
        if not plan_features.has_plan_feature(project, feature, user=auth.user):
            raise ForbiddenError(
                "この機能は Basic プラン限定です。",
                details={"required_plan_feature": feature.value},
            )
        return project

    return dependency


# よく使う組み合わせのショートカット（既存の Require* と同じ考え方）。
# ルーターは `dataset_id: int` を自分で宣言する必要がない（この依存関係が
# パスパラメータから解決する）— 戻り値の Dataset/Project をそのまま使う。
RequireDatasetAccess = Annotated[Dataset, Depends(require_dataset_access())]
RequireDatasetManageDatasets = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.MANAGE_DATASETS))
]
RequireDatasetEditGtfs = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.EDIT_GTFS))
]
RequireDatasetImport = Annotated[Dataset, Depends(require_dataset_permission(Permission.IMPORT))]
RequireDatasetExport = Annotated[Dataset, Depends(require_dataset_permission(Permission.EXPORT))]
RequireDatasetApplyDiff = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.APPLY_DIFF))
]
RequireDatasetUseRouting = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.USE_ROUTING))
]
RequireDatasetManageRealtime = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.MANAGE_REALTIME))
]
RequireDatasetViewAudit = Annotated[
    Dataset, Depends(require_dataset_permission(Permission.VIEW_AUDIT))
]

# 料金プラン(free/basic)によるゲート。役割ベースの Require* とは別軸なので
# 名前を分けている（`RequireDatasetRouteShape`/`RequireDatasetGisAnalysis`）。
# 時刻表(バス停時刻表・マイ時刻表)は free でも使える一般機能のため、ここには
# 無い(`RequireDatasetAccess` だけで足りる)。
RequireDatasetRouteShape = Annotated[
    Dataset, Depends(require_dataset_plan_feature(PlanFeature.ROUTE_SHAPE))
]
RequireDatasetGisAnalysis = Annotated[
    Dataset, Depends(require_dataset_plan_feature(PlanFeature.GIS_ANALYSIS))
]

RequireProjectAccess = Annotated[Project, Depends(require_project_access())]
RequireProjectEditGtfs = Annotated[
    Project, Depends(require_project_permission(Permission.EDIT_GTFS))
]
RequireProjectViewAudit = Annotated[
    Project, Depends(require_project_permission(Permission.VIEW_AUDIT))
]
RequireProjectGisAnalysis = Annotated[
    Project, Depends(require_project_plan_feature(PlanFeature.GIS_ANALYSIS))
]
