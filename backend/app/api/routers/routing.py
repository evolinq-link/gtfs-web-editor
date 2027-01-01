"""経路探索エンドポイント（要件21 / 22 / API 設計 7章）。

**すべて読み取り専用で、DB を変更しない。** 応答に `shape_pk` や保存済み ID を
含めないのは、「Preview を見てから明示的に保存する」という操作手順（要件21）を
API の形で守るためである。保存は `PUT /shapes/{pk}/points` だけが行う。

**`route`/`match` は Dataset スコープ。** 経路探索は「ルートから Shape を
作る」機能そのもの(Shape Editor の経路探索セクション)であり、料金プラン
(free/basic)による制限の対象になる（`app/security/plan_features.py`）。
プラン判定には Project が要るため、座標だけを受け取るこの2エンドポイントも
`dataset_id` を path に持たせて Dataset スコープにしている（`capabilities`
は「エンジンが設定されているか」という事実だけなので対象外）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import (
    CurrentAuth,
    DbSession,
    RequireDatasetRouteShape,
    RequireDatasetUseRouting,
)
from app.api.schemas.routing import (
    CapabilitiesResponse,
    MatchRequest,
    RouteRequest,
    ShapeCandidateRequest,
)
from app.integrations.routing import Waypoint, get_routing_adapter
from app.security import routing_key
from app.services import shape_candidate_service

router = APIRouter(prefix="/api", tags=["routing"])


def _waypoints(items: list[Any]) -> list[Waypoint]:
    return [Waypoint(lat=item.lat, lon=item.lon, type=item.type) for item in items]


def _user_api_key(auth: CurrentAuth) -> str | None:
    """この利用者の GraphHopper API キー（復号済み）。未設定なら None。

    経路探索エンジンの認証キーは利用者ごとの設定（アカウント設定画面）で
    あり、システム全体の設定ではない（設計書 H-1 / 1つの鍵を全テナントで
    共有すると、無料枠・レート制限を奪い合うため）。
    """
    if auth.user.routing_api_key_encrypted is None:
        return None
    return routing_key.decrypt_api_key(auth.user.routing_api_key_encrypted)


@router.get(
    "/routing/capabilities",
    response_model=CapabilitiesResponse,
    summary="経路探索エンジンの能力",
    description=(
        "`configured: false` のとき、フロントは経路生成 UI を無効表示する。"
        "**手動での形状編集は影響を受けない**（設計書 H-1）。この利用者が"
        "API キーを登録しているかどうかで結果が変わる。"
    ),
)
def capabilities(auth: CurrentAuth) -> CapabilitiesResponse:
    adapter = get_routing_adapter(_user_api_key(auth))
    return CapabilitiesResponse.model_validate(adapter.capabilities().to_dict())


@router.post(
    "/datasets/{dataset_id}/routing/route",
    summary="経路探索（Preview）",
    description=(
        "地点列を結ぶ経路を返す。**保存はしない。** 応答に保存用の ID は含まれない（要件22）。"
    ),
    responses={
        403: {"description": "FORBIDDEN(役割不足 / Basic プラン限定)"},
        409: {"description": "ROUTING_NOT_CONFIGURED"},
        422: {"description": "ROUTING_NO_ROUTE / ROUTING_TOO_MANY_WAYPOINTS"},
        502: {"description": "ROUTING_ENGINE_ERROR"},
        504: {"description": "ROUTING_TIMEOUT"},
    },
)
def route(
    payload: RouteRequest,
    dataset: RequireDatasetUseRouting,
    plan_check: RequireDatasetRouteShape,
    auth: CurrentAuth,
) -> dict[str, Any]:
    adapter = get_routing_adapter(_user_api_key(auth))
    result = adapter.route(
        _waypoints(payload.waypoints),
        costing=payload.costing,
        exclude_locations=_waypoints(payload.exclude_locations),
    )
    return shape_candidate_service.simplify_result(result, payload.simplify_tolerance_m)


@router.post(
    "/datasets/{dataset_id}/routing/match",
    summary="マップマッチング",
    description="与えた点列を道路へ吸着させる。対応しないエンジンでは 409。",
    responses={
        403: {"description": "FORBIDDEN(役割不足 / Basic プラン限定)"},
        409: {"description": "ROUTING_NOT_CONFIGURED"},
    },
)
def match(
    payload: MatchRequest,
    dataset: RequireDatasetUseRouting,
    plan_check: RequireDatasetRouteShape,
    auth: CurrentAuth,
) -> dict[str, Any]:
    adapter = get_routing_adapter(_user_api_key(auth))
    result = adapter.match(_waypoints(payload.points), costing=payload.costing)
    return shape_candidate_service.simplify_result(result, payload.simplify_tolerance_m)


@router.post(
    "/datasets/{dataset_id}/trips/{trip_pk}/shape-candidate",
    summary="Trip の停留所列から Shape 候補を生成",
    description=(
        "停車順の停留所座標を経由地として経路探索する糖衣（要件21 の操作手順を"
        "最短手数にするための入口）。**これも読み取り専用**で、保存経路は増やさない。"
    ),
    responses={
        403: {"description": "FORBIDDEN(役割不足 / Basic プラン限定)"},
        409: {"description": "ROUTING_NOT_CONFIGURED"},
        422: {"description": "ROUTING_NO_ROUTE / 停留所に座標が無い"},
    },
)
def shape_candidate(
    trip_pk: int,
    payload: ShapeCandidateRequest,
    dataset: RequireDatasetUseRouting,
    plan_check: RequireDatasetRouteShape,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return shape_candidate_service.generate(
        db,
        dataset,
        trip_pk,
        costing=payload.costing,
        mode=payload.mode,
        user_api_key=_user_api_key(auth),
        from_stop_sequence=payload.from_stop_sequence,
        to_stop_sequence=payload.to_stop_sequence,
        simplify_tolerance_m=payload.simplify_tolerance_m,
    )
