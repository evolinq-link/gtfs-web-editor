"""地図用エンドポイント（API 設計 6-8）。

`/api/datasets/{ds}/geo/*` と、Trip / Route の地図一式。

**属性を削り、打ち切りを必ず返す。** 一覧 API と同じ形で返すと、地図の
初期表示で数千件 × 十数列を運ぶことになる。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import DbSession, RequireDatasetAccess
from app.services import geo_service

router = APIRouter(prefix="/api/datasets", tags=["geo"])

BBoxQuery = Query(
    default=None,
    description="minLon,minLat,maxLon,maxLat。PostGIS の GIST 索引で絞り込む",
)
ZoomQuery = Query(default=None, ge=0, le=22, description="サーバ側の間引き判断に使う")
LimitQuery = Query(
    default=None,
    ge=1,
    le=geo_service.MAX_LIMIT,
    description=f"既定 {geo_service.DEFAULT_LIMIT} / 最大 {geo_service.MAX_LIMIT}",
)


@router.get(
    "/{dataset_id}/geo/stops",
    summary="Stops（GeoJSON）",
    description=(
        "bbox で絞り込む。上限を超えた場合は truncated: true を返す"
        "（表示から漏れた件数を黙って隠さない）。"
    ),
)
def geo_stops(
    dataset: RequireDatasetAccess,
    db: DbSession,
    bbox: str | None = BBoxQuery,
    zoom: int | None = ZoomQuery,
    limit: int | None = LimitQuery,
    route_pk: int | None = Query(default=None, description="この Route の停留所に絞る"),
    trip_pk: int | None = Query(default=None, description="この Trip の停留所に絞る"),
) -> dict[str, Any]:
    collection = geo_service.stops_geojson(
        db,
        dataset,
        bbox=geo_service.parse_bbox(bbox),
        limit=limit,
        route_pk=route_pk,
        trip_pk=trip_pk,
    )
    return collection.to_dict()


@router.get(
    "/{dataset_id}/geo/shapes",
    summary="Shapes（GeoJSON）",
    description="既定は簡略化ジオメトリ。全点が必要な場合は simplified=false。",
)
def geo_shapes(
    dataset: RequireDatasetAccess,
    db: DbSession,
    bbox: str | None = BBoxQuery,
    limit: int | None = LimitQuery,
    simplified: bool = Query(default=True, description="簡略化ジオメトリを使うか"),
) -> dict[str, Any]:
    collection = geo_service.shapes_geojson(
        db,
        dataset,
        bbox=geo_service.parse_bbox(bbox),
        limit=limit,
        simplified=simplified,
    )
    return collection.to_dict()


@router.get(
    "/{dataset_id}/geo/bounds",
    summary="Dataset 全体の外接矩形",
    description="地図の初期表示位置に使う。停留所が無い Dataset では null。",
)
def geo_bounds(dataset: RequireDatasetAccess, db: DbSession) -> dict[str, Any]:
    return {"bounds": geo_service.dataset_bounds(db, dataset)}


@router.get(
    "/{dataset_id}/trips/{trip_pk}/map",
    summary="Trip の地図描画一式",
    description="Trip・Shape・停留所列を 1 リクエストで返す（要件14）。",
)
def trip_map(dataset: RequireDatasetAccess, trip_pk: int, db: DbSession) -> dict[str, Any]:
    return geo_service.trip_map(db, dataset, trip_pk)


@router.get(
    "/{dataset_id}/routes/{route_pk}/map",
    summary="Route の地図描画一式",
    description="利用 Trip 数の多い Shape から返す。上限を超えたら shapes_truncated。",
)
def route_map(dataset: RequireDatasetAccess, route_pk: int, db: DbSession) -> dict[str, Any]:
    return geo_service.route_map(db, dataset, route_pk)
