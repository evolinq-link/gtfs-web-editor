"""差分（Diff）エンドポイント（API 設計 9章 / 要件25）。

**編集を持ち運ぶための入口。** ダイヤ改正で Dataset を作り直したときに、前の
Dataset で直した内容を再び手で入れさせない。

`/api/diff-sets` は Dataset に属さない（別 Dataset へ当てるものなので）。
適用だけは対象が要るので `/api/datasets/{ds}/diff-sets/{id}/...` に置く。

**複数事業者対応の例外がいくつかある。**
- `DiffSet` は「由来の Dataset が消えても残す」設計（`source_dataset_id`
  は SET NULL）。この Router のほとんどの操作は `diff_set_id` だけを受け、
  `dataset_id` をパスに持たない。そのため `RequireDatasetXxx` には乗らず、
  `_ensure_diff_set_access`/`_ensure_diff_set_permission` で、由来の Dataset
  から Project を解決して確認する（`tests/test_authorization_boundary.py`
  の許可リストにこのファイルを明記）。由来が無い（`source_dataset_id`
  が NULL）差分は、どの事業者のものか分からないためシステム管理者専用。
- `import_diff_set`（JSON からの取り込み）は、取り込む時点でどの Dataset
  にも紐付いていない（`source_dataset_id` を持たない差分になりうる）ため、
  事業者単位のスコープを付けようがない。**ここだけは既存どおりシステム
  管理者・グローバル editor 権限のままにする**（今回のスコープ外の課題として
  残す）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentAuth, DbSession, RequireDatasetApplyDiff, RequireEditGtfs
from app.errors import ForbiddenError, NotFoundError
from app.models.dataset import Dataset
from app.models.diff import DiffSet
from app.models.user import User
from app.security import project_scope
from app.security.permissions import Permission
from app.services import diff_service

router = APIRouter(prefix="/api/diff-sets", tags=["diff"])
# 適用は対象の Dataset に対して行う（別のプレフィックス）
apply_router = APIRouter(prefix="/api/datasets", tags=["diff"])


def _diff_set_project_id(db: DbSession, diff_set: DiffSet) -> int | None:
    if diff_set.source_dataset_id is None:
        return None
    dataset = db.get(Dataset, diff_set.source_dataset_id)
    return dataset.project_id if dataset is not None else None


def _ensure_diff_set_access(db: DbSession, diff_set: DiffSet, *, user: User) -> None:
    """由来の Dataset から Project を解決し、所属を確認する（閲覧用）。"""
    project_id = _diff_set_project_id(db, diff_set)
    if project_id is None:
        if not user.is_system_admin:
            raise NotFoundError("差分が見つかりません。")
        return
    if not project_scope.can_access_project_data(db, user=user, project_id=project_id):
        raise NotFoundError("差分が見つかりません。")


def _ensure_diff_set_permission(
    db: DbSession, diff_set: DiffSet, *, user: User, permission: Permission
) -> None:
    """`_ensure_diff_set_access` に加え、指定した権限も要求する（操作用）。"""
    _ensure_diff_set_access(db, diff_set, user=user)
    project_id = _diff_set_project_id(db, diff_set)
    if project_id is None:
        return  # is_system_admin であることは _ensure_diff_set_access で確認済み
    if not project_scope.has_project_permission(
        db, user=user, project_id=project_id, permission=permission
    ):
        raise ForbiddenError(
            "この操作を行う権限がありません。", details={"required_permission": permission.value}
        )


class DiffSetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    source_dataset_id: int | None
    base_dataset_sha256: str | None
    status: str
    entry_count: int
    format_version: str
    created_at: datetime


class DiffEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    table_name: str
    operation: str
    record_key: dict[str, Any]
    before_data: dict[str, Any] | None
    after_data: dict[str, Any] | None
    applied_at: datetime | None
    apply_error: str | None


class DiffSetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    source_dataset_id: int
    since: datetime | None = Field(
        default=None, alias="from", description="この時刻以降の編集を対象にする"
    )
    until: datetime | None = Field(default=None, alias="to")
    tables: list[str] | None = Field(
        default=None, description="対象テーブル。省略すると編集された全テーブル"
    )

    model_config = ConfigDict(populate_by_name=True)


class DryRunResponse(BaseModel):
    applicable: bool
    summary: dict[str, int]
    unresolvable: list[dict[str, Any]]
    base_matches: bool
    base_warning: str | None


class ApplyRequest(BaseModel):
    force: bool = Field(
        default=False,
        description="**admin のみ。** 当てられないエントリがあっても残りを当てる",
    )


class ApplyResponse(BaseModel):
    applied: int
    failed: list[dict[str, Any]]
    validation_run_id: int = Field(description="適用後の検査（要件25 で必須）")
    error_count: int


@router.get("", response_model=list[DiffSetRead], summary="差分の一覧")
def list_diff_sets(auth: CurrentAuth, db: DbSession) -> list[DiffSetRead]:
    return [
        DiffSetRead.model_validate(item) for item in diff_service.list_diff_sets(db, user=auth.user)
    ]


@router.post(
    "",
    response_model=DiffSetRead,
    status_code=status.HTTP_201_CREATED,
    summary="差分の作成（編集履歴から）",
    description=(
        "**監査ログから組み立てる**（設計書 E-8）。編集のたびに差分を書く仕組みに"
        "すると記録の二重管理になるため、全書き込みが残る監査ログを唯一の真実にする。"
        "同じ行への複数回の編集は 1 件にまとめる（適用先で中間状態を経由させない）。"
    ),
)
def create_diff_set(
    payload: DiffSetCreate, auth: CurrentAuth, db: DbSession, response: Response
) -> DiffSetRead:
    # **`source_dataset_id` は body から来る。** `create_dataset` の
    # `project_id` と同じ理由でパスパラメータの依存関係には乗らないので、
    # ここで明示的に確認する。
    dataset = project_scope.get_accessible_dataset(db, payload.source_dataset_id, user=auth.user)
    if not project_scope.has_project_permission(
        db, user=auth.user, project_id=dataset.project_id, permission=Permission.EDIT_GTFS
    ):
        raise ForbiddenError(
            "この操作を行う権限がありません。",
            details={"required_permission": Permission.EDIT_GTFS.value},
        )
    diff_set = diff_service.create_from_audit(
        db,
        name=payload.name,
        description=payload.description,
        source_dataset=dataset,
        since=payload.since,
        until=payload.until,
        tables=payload.tables,
        actor=auth.user,
    )
    response.headers["Location"] = f"/api/diff-sets/{diff_set.id}"
    return DiffSetRead.model_validate(diff_set)


@router.get("/{diff_set_id}", response_model=DiffSetRead, summary="差分の取得")
def get_diff_set(diff_set_id: int, auth: CurrentAuth, db: DbSession) -> DiffSetRead:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_access(db, diff_set, user=auth.user)
    return DiffSetRead.model_validate(diff_set)


@router.get("/{diff_set_id}/entries", response_model=list[DiffEntryRead], summary="エントリ一覧")
def list_entries(diff_set_id: int, auth: CurrentAuth, db: DbSession) -> list[DiffEntryRead]:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_access(db, diff_set, user=auth.user)
    return [
        DiffEntryRead.model_validate(item) for item in diff_service.list_entries(db, diff_set_id)
    ]


@router.get(
    "/{diff_set_id}/export",
    summary="差分の JSON ダウンロード",
    description="**別インスタンスへ渡せる形**（要件25）。`record_key` は GTFS の自然キー。",
)
def export_diff_set(diff_set_id: int, auth: CurrentAuth, db: DbSession) -> dict[str, Any]:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_access(db, diff_set, user=auth.user)
    return diff_service.to_json(db, diff_set)


@router.post(
    "/import",
    response_model=DiffSetRead,
    status_code=status.HTTP_201_CREATED,
    summary="差分の JSON 取り込み",
    description="**未知の形式は受け取らない**（`format_version` を検査する）。",
    responses={422: {"description": "VALIDATION_ERROR（形式・テーブル名・操作が不正）"}},
)
def import_diff_set(payload: dict[str, Any], auth: RequireEditGtfs, db: DbSession) -> DiffSetRead:
    return DiffSetRead.model_validate(diff_service.from_json(db, payload, actor=auth.user))


@router.delete("/{diff_set_id}", status_code=status.HTTP_204_NO_CONTENT, summary="差分の削除")
def delete_diff_set(diff_set_id: int, auth: CurrentAuth, db: DbSession) -> Response:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_permission(db, diff_set, user=auth.user, permission=Permission.EDIT_GTFS)
    diff_service.delete_diff_set(db, diff_set_id, actor=auth.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -----------------------------------------------------------------------------
# 適用（対象の Dataset に対して行う）
# -----------------------------------------------------------------------------
@apply_router.post(
    "/{dataset_id}/diff-sets/{diff_set_id}/dry-run",
    response_model=DryRunResponse,
    summary="適用の事前検査",
    description=(
        "**当てる前に試す。** 何件当てられて何件当てられないかを先に示す"
        "（「適用してみたら途中で止まった」を作らない）。"
        "作られた元と内容が違う Dataset には `base_matches: false` で警告する。"
    ),
)
def dry_run(
    diff_set_id: int,
    dataset: RequireDatasetApplyDiff,
    auth: CurrentAuth,
    db: DbSession,
) -> DryRunResponse:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_access(db, diff_set, user=auth.user)
    result = diff_service.dry_run(db, dataset, diff_set)

    return DryRunResponse(
        applicable=result.applicable,
        summary={
            "total": result.total,
            "resolvable": result.resolvable,
            "unresolvable": len(result.unresolvable),
        },
        unresolvable=result.unresolvable,
        base_matches=result.base_matches,
        base_warning=result.base_warning,
    )


@apply_router.post(
    "/{dataset_id}/diff-sets/{diff_set_id}/apply",
    response_model=ApplyResponse,
    summary="差分の適用",
    description=(
        "**適用したら必ず検査する**（要件25）。応答の `validation_run_id` が結果。\n\n"
        "当てられないエントリがあると 422 `DIFF_APPLY_FAILED`。admin は `force` で"
        "残りだけ当てられる。**1 件の失敗で全部を止めない** — 失敗した entry に"
        "理由を残し、残りは当てる。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "DIFF_APPLY_FAILED"},
    },
)
def apply_diff(
    diff_set_id: int,
    payload: ApplyRequest,
    dataset: RequireDatasetApplyDiff,
    auth: CurrentAuth,
    db: DbSession,
) -> ApplyResponse:
    diff_set = diff_service.get_diff_set(db, diff_set_id)
    _ensure_diff_set_permission(db, diff_set, user=auth.user, permission=Permission.EDIT_GTFS)

    # **`force` は今回のスコープでは変更しない**（グローバル admin=システム
    # 管理者のみ、保守的に維持する）。Project 内 owner へ広げるかは別途相談。
    force = payload.force and auth.user.role == "admin"
    result = diff_service.apply_diff(db, dataset, diff_set, force=force, actor=auth.user)
    return ApplyResponse.model_validate(result)
