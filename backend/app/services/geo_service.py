"""地図描画用のジオメトリ取得（API 設計 6-8）。

一覧 API とは別に置く理由は 2 つある。

  1. **属性を削る。** 地図に必要なのは座標と数個のラベルだけで、
     stops の 16 列を 5,000 件返すのは無駄である
  2. **打ち切りを明示できる。** 一覧の `has_more` とは意味が違う。
     間引きや上限で表示から漏れた場合、`truncated` を必ず返す
     （出さないと「地図に無いから存在しない」と誤解される）

ジオメトリの生成は PostGIS 側で行い、GeoJSON 文字列で受け取る。Python 側で
座標を組み立てると数千件で無視できない時間になる。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Select, func, select, text
from sqlalchemy.orm import Session

from app.errors import NotFoundError, ValidationError
from app.gtfs.gtfs_time import format_time
from app.models.dataset import Dataset
from app.models.gtfs.core import Route, Shape, Stop, StopTime, Trip

# 既定と上限（API 設計 6-8）
DEFAULT_LIMIT = 5_000
MAX_LIMIT = 20_000
# Trip / Route の地図に含める停留所数の上限
MAX_STOPS_PER_TRIP = 5_000


@dataclass(frozen=True, slots=True)
class BBox:
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float


@dataclass(slots=True)
class FeatureCollection:
    features: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    total_in_bbox: int | None = None
    # 地図上の件数と非表示理由を説明するための集計（Shapes で使う）
    total: int | None = None
    total_without_geometry: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "FeatureCollection",
            "features": self.features,
            "truncated": self.truncated,
            "total_in_bbox": self.total_in_bbox,
            "total": self.total,
            "total_without_geometry": self.total_without_geometry,
        }


def parse_bbox(raw: str | None) -> BBox | None:
    """`minLon,minLat,maxLon,maxLat` を解釈する。"""
    if raw is None or not raw.strip():
        return None

    parts = [item.strip() for item in raw.split(",")]
    if len(parts) != 4:
        raise ValidationError(
            "bbox は minLon,minLat,maxLon,maxLat の 4 値で指定してください。",
            details={"field": "bbox", "value": raw},
        )

    try:
        min_lon, min_lat, max_lon, max_lat = (float(item) for item in parts)
    except ValueError as exc:
        raise ValidationError(
            "bbox の値が数値ではありません。",
            details={"field": "bbox", "value": raw},
        ) from exc

    if not (-180 <= min_lon <= 180 and -180 <= max_lon <= 180):
        raise ValidationError("bbox の経度が範囲外です。", details={"field": "bbox"})
    if not (-90 <= min_lat <= 90 and -90 <= max_lat <= 90):
        raise ValidationError("bbox の緯度が範囲外です。", details={"field": "bbox"})
    if min_lon > max_lon or min_lat > max_lat:
        raise ValidationError(
            "bbox の最小値が最大値を超えています。",
            details={"field": "bbox", "value": raw},
        )

    return BBox(min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat)


def normalize_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def _bbox_condition(column: Any, bbox: BBox) -> Any:
    """GIST インデックスが効く形の bbox 条件（`&&` 演算子）。"""
    envelope = func.ST_MakeEnvelope(bbox.min_lon, bbox.min_lat, bbox.max_lon, bbox.max_lat, 4326)
    return column.op("&&")(envelope)


def _apply_stop_scope(
    statement: Select[Any],
    *,
    route_pk: int | None,
    trip_pk: int | None,
) -> Select[Any]:
    """特定 Route / Trip の停留所に絞る（API 設計 6-8 のパラメータ）。"""
    if trip_pk is not None:
        return statement.where(
            Stop.pk.in_(select(StopTime.stop_pk).where(StopTime.trip_pk == trip_pk))
        )
    if route_pk is not None:
        return statement.where(
            Stop.pk.in_(
                select(StopTime.stop_pk)
                .join(Trip, Trip.pk == StopTime.trip_pk)
                .where(Trip.route_pk == route_pk)
            )
        )
    return statement


def stops_geojson(
    session: Session,
    dataset: Dataset,
    *,
    bbox: BBox | None = None,
    limit: int | None = None,
    route_pk: int | None = None,
    trip_pk: int | None = None,
) -> FeatureCollection:
    """Stops の GeoJSON。"""
    resolved_limit = normalize_limit(limit)

    statement = select(
        Stop.pk,
        Stop.stop_id,
        Stop.stop_name,
        Stop.location_type,
        Stop.stop_lon,
        Stop.stop_lat,
        # **運賃ゾーンも返す。** 地図でゾーンを塗り分けて編集するため
        # （別の口を作ると、地図と一覧でゾーンの見え方がずれる）
        Stop.zone_id,
    ).where(Stop.dataset_id == dataset.id, Stop.geom.isnot(None))

    if bbox is not None:
        statement = statement.where(_bbox_condition(Stop.geom, bbox))
    statement = _apply_stop_scope(statement, route_pk=route_pk, trip_pk=trip_pk)

    # 打ち切りを検出するため 1 件多く読む
    rows = session.execute(statement.order_by(Stop.pk).limit(resolved_limit + 1)).all()
    truncated = len(rows) > resolved_limit
    rows = rows[:resolved_limit]

    features = [
        {
            "type": "Feature",
            "id": pk,
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "stop_id": stop_id,
                "stop_name": stop_name,
                "location_type": location_type,
                "zone_id": zone_id,
            },
        }
        for pk, stop_id, stop_name, location_type, lon, lat, zone_id in rows
    ]

    total: int | None = None
    if truncated:
        # 打ち切ったときだけ全体数を数える（利用者に規模を伝えるため）
        count_statement = select(func.count()).select_from(statement.order_by(None).subquery())
        total = session.scalar(count_statement)

    return FeatureCollection(features=features, truncated=truncated, total_in_bbox=total)


def shapes_geojson(
    session: Session,
    dataset: Dataset,
    *,
    bbox: BBox | None = None,
    limit: int | None = None,
    simplified: bool = True,
) -> FeatureCollection:
    """Shapes の GeoJSON。

    既定で簡略化ジオメトリ（`geom_simplified`）を使う。全点を返すと 1 本で
    数千点になり、地図の初期表示が重くなる（設計書 C-4 の性能対策）。
    Shape Editor は一覧ではなく `shapes/{pk}/points` を使う。
    """
    resolved_limit = normalize_limit(limit)
    geometry_column = Shape.geom_simplified if simplified else Shape.geom

    # 簡略化ジオメトリが無い（未生成）行は元のジオメトリで代替する
    geometry = func.coalesce(geometry_column, Shape.geom)

    statement = (
        select(
            Shape.pk,
            Shape.shape_id,
            Shape.point_count,
            Shape.total_distance_m,
            func.ST_AsGeoJSON(geometry).label("geojson"),
        )
        .where(Shape.dataset_id == dataset.id, Shape.geom.isnot(None))
        .order_by(Shape.pk)
    )

    if bbox is not None:
        statement = statement.where(_bbox_condition(Shape.geom, bbox))

    rows = session.execute(statement.limit(resolved_limit + 1)).all()
    truncated = len(rows) > resolved_limit
    rows = rows[:resolved_limit]

    features = [
        {
            "type": "Feature",
            "id": pk,
            "geometry": json.loads(geojson) if geojson else None,
            "properties": {
                "shape_id": shape_id,
                "point_count": point_count,
                "total_distance_m": float(distance) if distance is not None else None,
                "simplified": simplified,
            },
        }
        for pk, shape_id, point_count, distance, geojson in rows
    ]

    # **総数と非表示理由を返す。** 地図は表示範囲（bbox）と上限で一部だけを
    # 描くため、件数を出さないと「地図に無いから存在しない」と誤解される。
    total, with_geometry = session.execute(
        select(func.count(Shape.pk), func.count(Shape.geom)).where(Shape.dataset_id == dataset.id)
    ).one()

    count_statement = (
        select(func.count())
        .select_from(Shape)
        .where(Shape.dataset_id == dataset.id, Shape.geom.isnot(None))
    )
    if bbox is not None:
        count_statement = count_statement.where(_bbox_condition(Shape.geom, bbox))
    total_in_bbox = session.scalar(count_statement) or 0

    return FeatureCollection(
        features=features,
        truncated=truncated,
        total_in_bbox=total_in_bbox,
        total=total or 0,
        total_without_geometry=(total or 0) - (with_geometry or 0),
    )


def _shape_payload(session: Session, shape_pk: int | None) -> dict[str, Any] | None:
    if shape_pk is None:
        return None

    row = session.execute(
        select(
            Shape.pk,
            Shape.shape_id,
            Shape.point_count,
            Shape.total_distance_m,
            Shape.geom_stale,
            func.ST_AsGeoJSON(Shape.geom).label("geojson"),
        ).where(Shape.pk == shape_pk)
    ).first()

    if row is None:
        return None

    pk, shape_id, point_count, distance, stale, geojson = row
    trip_count = session.scalar(select(func.count()).select_from(Trip).where(Trip.shape_pk == pk))

    return {
        "pk": pk,
        "shape_id": shape_id,
        "geometry": json.loads(geojson) if geojson else None,
        "point_count": point_count,
        "total_distance_m": float(distance) if distance is not None else None,
        "geom_stale": stale,
        "trip_count": trip_count or 0,
    }


def trip_map(session: Session, dataset: Dataset, trip_pk: int) -> dict[str, Any]:
    """Trip の地図描画一式（API 設計 6-8）。

    **1 リクエストで Trip Editor と地図が揃う。** Trip・Shape・停留所列を
    別々に取らせると、画面を開くたびに 3 往復し、しかも 3 つの時点の
    データが混ざる。
    """
    trip = session.execute(
        select(Trip).where(Trip.pk == trip_pk, Trip.dataset_id == dataset.id)
    ).scalar_one_or_none()

    if trip is None:
        raise NotFoundError("Trip が見つかりません。", details={"trip_pk": trip_pk})

    route_payload: dict[str, Any] | None = None
    if trip.route_pk is not None:
        route_row = session.execute(
            select(
                Route.pk,
                Route.route_id,
                Route.route_short_name,
                Route.route_long_name,
                Route.route_color,
                Route.route_text_color,
                Route.route_type,
            ).where(Route.pk == trip.route_pk)
        ).first()
        if route_row is not None:
            route_payload = {
                "pk": route_row[0],
                "route_id": route_row[1],
                "route_short_name": route_row[2],
                "route_long_name": route_row[3],
                "route_color": route_row[4],
                "route_text_color": route_row[5],
                "route_type": route_row[6],
            }

    stop_rows = session.execute(
        select(
            StopTime.pk,
            StopTime.stop_sequence,
            StopTime.arrival_time,
            StopTime.departure_time,
            StopTime.timepoint,
            StopTime.stop_headsign,
            StopTime.raw_stop_id,
            Stop.pk,
            Stop.stop_id,
            Stop.stop_name,
            Stop.stop_lon,
            Stop.stop_lat,
        )
        .outerjoin(Stop, Stop.pk == StopTime.stop_pk)
        .where(StopTime.trip_pk == trip_pk)
        .order_by(StopTime.stop_sequence)
        .limit(MAX_STOPS_PER_TRIP + 1)
    ).all()

    stops_truncated = len(stop_rows) > MAX_STOPS_PER_TRIP
    stop_rows = stop_rows[:MAX_STOPS_PER_TRIP]

    stops: list[dict[str, Any]] = []
    for row in stop_rows:
        (
            stop_time_pk,
            sequence,
            arrival,
            departure,
            timepoint,
            headsign,
            raw_stop_id,
            stop_pk,
            stop_id,
            stop_name,
            lon,
            lat,
        ) = row

        stops.append(
            {
                "stop_sequence": sequence,
                "stop_time_pk": stop_time_pk,
                # 参照が壊れている行は stop が null になる（設計書 D-1 原則2）。
                # 黙って飛ばさず、raw_stop_id を添えて返す。
                "stop": (
                    {"pk": stop_pk, "stop_id": stop_id, "stop_name": stop_name}
                    if stop_pk is not None
                    else None
                ),
                "raw_stop_id": raw_stop_id,
                "geometry": (
                    {"type": "Point", "coordinates": [lon, lat]}
                    if lon is not None and lat is not None
                    else None
                ),
                "arrival_time": format_time(arrival),
                "departure_time": format_time(departure),
                "timepoint": timepoint,
                "stop_headsign": headsign,
            }
        )

    return {
        "trip": {
            "pk": trip.pk,
            "trip_id": trip.trip_id,
            "trip_headsign": trip.trip_headsign,
            "direction_id": trip.direction_id,
            "jp_pattern_id": trip.jp_pattern_id,
            "jp_trip_desc": trip.jp_trip_desc,
            "route": route_payload,
        },
        "shape": _shape_payload(session, trip.shape_pk),
        "stops": stops,
        "stops_truncated": stops_truncated,
    }


def route_map(
    session: Session,
    dataset: Dataset,
    route_pk: int,
    *,
    shape_limit: int = 50,
) -> dict[str, Any]:
    """Route の地図描画一式。

    Route に紐づく Shape は方向・経由地違いで数十本になる。全部返すと
    重ねて描いても読めないため、**利用 Trip 数の多い順**に上限を設けて返し、
    打ち切りを明示する。
    """
    route = session.execute(
        select(Route).where(Route.pk == route_pk, Route.dataset_id == dataset.id)
    ).scalar_one_or_none()

    if route is None:
        raise NotFoundError("Route が見つかりません。", details={"route_pk": route_pk})

    shape_rows = session.execute(
        select(
            Shape.pk,
            Shape.shape_id,
            func.count(Trip.pk).label("trip_count"),
            func.ST_AsGeoJSON(func.coalesce(Shape.geom_simplified, Shape.geom)).label("geojson"),
        )
        .join(Trip, Trip.shape_pk == Shape.pk)
        .where(Trip.route_pk == route_pk, Shape.geom.isnot(None))
        .group_by(Shape.pk, Shape.shape_id, Shape.geom_simplified, Shape.geom)
        .order_by(func.count(Trip.pk).desc(), Shape.pk)
        .limit(shape_limit + 1)
    ).all()

    shapes_truncated = len(shape_rows) > shape_limit
    shape_rows = shape_rows[:shape_limit]

    # 上限で切ったときの総数を返す（非表示理由を画面で説明するため）
    shapes_total = (
        session.scalar(
            select(func.count(func.distinct(Shape.pk)))
            .join(Trip, Trip.shape_pk == Shape.pk)
            .where(Trip.route_pk == route_pk, Shape.geom.isnot(None))
        )
        or 0
    )

    stops = stops_geojson(session, dataset, route_pk=route_pk)

    return {
        "route": {
            "pk": route.pk,
            "route_id": route.route_id,
            "route_short_name": route.route_short_name,
            "route_long_name": route.route_long_name,
            "route_color": route.route_color,
            "route_text_color": route.route_text_color,
            "route_type": route.route_type,
        },
        "shapes": [
            {
                "pk": pk,
                "shape_id": shape_id,
                "trip_count": trip_count,
                "geometry": json.loads(geojson) if geojson else None,
            }
            for pk, shape_id, trip_count, geojson in shape_rows
        ],
        "shapes_truncated": shapes_truncated,
        "shapes_total": shapes_total,
        "stops": stops.to_dict(),
        "trip_count": session.scalar(
            select(func.count()).select_from(Trip).where(Trip.route_pk == route_pk)
        )
        or 0,
    }


def dataset_bounds(session: Session, dataset: Dataset) -> dict[str, float] | None:
    """Dataset 全体の外接矩形。地図の初期表示位置に使う。

    毎回全 Stops を取らせないために用意する。空の Dataset では None。
    """
    row = session.execute(
        text(
            "SELECT ST_XMin(extent), ST_YMin(extent), ST_XMax(extent), ST_YMax(extent) "
            "FROM (SELECT ST_Extent(geom) AS extent FROM stops WHERE dataset_id = :ds) AS box"
        ),
        {"ds": dataset.id},
    ).first()

    if row is None or row[0] is None:
        return None

    return {
        "min_lon": float(row[0]),
        "min_lat": float(row[1]),
        "max_lon": float(row[2]),
        "max_lat": float(row[3]),
    }


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "BBox",
    "FeatureCollection",
    "dataset_bounds",
    "normalize_limit",
    "parse_bbox",
    "route_map",
    "shapes_geojson",
    "stops_geojson",
    "trip_map",
]
