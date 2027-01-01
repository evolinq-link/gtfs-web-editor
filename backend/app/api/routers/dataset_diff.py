"""改正差分（Dataset 同士の比較）エンドポイント（コミュニティバス向け機能）。

**表示専用。** 既存の `/api/diff-sets`（監査ログ由来の差分を別 Dataset へ
適用する仕組み）とは別物で、こちらは 2 つの Dataset を突き合わせて
「何が変わったか」を見せるだけである。

**この Router だけの例外。** ここは 1 リクエストで Dataset を 2 つ
（`dataset_id` と `other_dataset_id`）同時に扱うため、`app/api/deps.py` の
`RequireDatasetAccess`（パスパラメータ 1 つ・`dataset_id` 固定）には乗らない。
代わりに `project_scope.get_accessible_dataset` を直接、両方に対して呼ぶ
（`tests/test_authorization_boundary.py` の許可リストにこのファイルを明記）。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentAuth, DbSession
from app.api.schemas.dataset_diff import DatasetComparisonRead, TripStopTimesDiffRead
from app.security import project_scope
from app.services import dataset_diff_service

router = APIRouter(prefix="/api/datasets", tags=["dataset-diff"])


@router.get(
    "/{dataset_id}/compare/{other_dataset_id}",
    response_model=DatasetComparisonRead,
    summary="2 つの Dataset を比較（改正差分）",
    description=(
        "`dataset_id` を改正前、`other_dataset_id` を改正後として、"
        "路線・停留所・運行日・便を自然キーで突き合わせる。"
        "便の停車時刻は署名（並び順込みの一致判定）だけをここで返し、"
        "実際の時刻は `.../trips/{trip_id}` で個別に取得する。"
    ),
)
def compare_datasets(
    dataset_id: int, other_dataset_id: int, auth: CurrentAuth, db: DbSession
) -> DatasetComparisonRead:
    base_dataset = project_scope.get_accessible_dataset(db, dataset_id, user=auth.user)
    target_dataset = project_scope.get_accessible_dataset(db, other_dataset_id, user=auth.user)
    comparison = dataset_diff_service.compare_datasets(db, base_dataset, target_dataset)
    return DatasetComparisonRead.model_validate(comparison)


@router.get(
    "/{dataset_id}/compare/{other_dataset_id}/trips/{trip_id}",
    response_model=TripStopTimesDiffRead,
    summary="1 便の停車時刻を改正前後で並べる",
    responses={404: {"description": "NOT_FOUND（両方の Dataset に無い）"}},
)
def trip_stop_times_diff(
    dataset_id: int,
    other_dataset_id: int,
    trip_id: str,
    auth: CurrentAuth,
    db: DbSession,
) -> TripStopTimesDiffRead:
    base_dataset = project_scope.get_accessible_dataset(db, dataset_id, user=auth.user)
    target_dataset = project_scope.get_accessible_dataset(db, other_dataset_id, user=auth.user)
    result = dataset_diff_service.trip_stop_times_diff(db, base_dataset, target_dataset, trip_id)
    return TripStopTimesDiffRead.model_validate(result)


__all__ = ["router"]
