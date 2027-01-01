"""GIS分析レイヤの地図配信(bbox 駆動)。

`geo_service.py` の Stops/Shapes 配信と全く同じ型を踏襲する: bbox は
`&&` 演算子で GiST 索引に効かせ、GeoJSON 化は PostGIS 側(`ST_AsGeoJSON`)
で行い、上限を超えたら `truncated` を返す。

**Project 設定と地図の bbox の両方で絞り込む。** 設定側(`ProjectGisLayer`)は
「そもそもこの Project でこの種別・この範囲が有効か」、地図側の bbox は
「今表示している範囲」を表す — 意味が異なるので両方 AND で効かせる。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.models.dataset import Dataset
from app.models.gis_layer import GisFeature, GisImportBatch, ProjectGisLayer
from app.services.geo_service import BBox, FeatureCollection, normalize_limit
from app.services.gis_import_service import validate_layer_type


def _envelope_condition(
    column: Any, min_lon: float, min_lat: float, max_lon: float, max_lat: float
) -> Any:
    envelope = func.ST_MakeEnvelope(min_lon, min_lat, max_lon, max_lat, 4326)
    return column.op("&&")(envelope)


def get_layer_config(session: Session, dataset: Dataset, layer_type: str) -> ProjectGisLayer | None:
    return session.scalar(
        select(ProjectGisLayer).where(
            ProjectGisLayer.project_id == dataset.project_id,
            ProjectGisLayer.layer_type == layer_type,
        )
    )


def layer_features_geojson(
    session: Session,
    dataset: Dataset,
    layer_type: str,
    *,
    bbox: BBox | None = None,
    limit: int | None = None,
) -> FeatureCollection:
    """この Project でこの種別が有効になっている範囲の GeoJSON。

    無効化されている(または設定が無い)場合は 404 にする。「表示できるが
    0 件」ではなく「そもそも見えない」ことを明示するため
    （`RequireDatasetGisAnalysis` を通過しても Project 側の有効化は別軸）。
    """
    validate_layer_type(layer_type)
    config = get_layer_config(session, dataset, layer_type)
    if config is None or not config.enabled:
        raise NotFoundError(
            "このデータはこの Project で有効化されていません。",
            details={"layer_type": layer_type},
        )

    resolved_limit = normalize_limit(limit)

    statement = (
        select(
            GisFeature.id,
            GisFeature.prefecture_code,
            GisFeature.properties,
            func.ST_AsGeoJSON(GisFeature.geom).label("geojson"),
        )
        .join(GisImportBatch, GisImportBatch.id == GisFeature.import_batch_id)
        .where(GisFeature.layer_type == layer_type, GisImportBatch.status == "completed")
    )

    if config.prefecture_codes:
        statement = statement.where(GisFeature.prefecture_code.in_(config.prefecture_codes))
    if config.bbox:
        statement = statement.where(
            _envelope_condition(
                GisFeature.geom,
                config.bbox["min_lon"],
                config.bbox["min_lat"],
                config.bbox["max_lon"],
                config.bbox["max_lat"],
            )
        )
    if bbox is not None:
        statement = statement.where(
            _envelope_condition(
                GisFeature.geom, bbox.min_lon, bbox.min_lat, bbox.max_lon, bbox.max_lat
            )
        )

    rows = session.execute(statement.order_by(GisFeature.id).limit(resolved_limit + 1)).all()
    truncated = len(rows) > resolved_limit
    rows = rows[:resolved_limit]

    features = [
        {
            "type": "Feature",
            "id": feature_id,
            "geometry": json.loads(geojson) if geojson else None,
            "properties": {**(properties or {}), "prefecture_code": prefecture_code},
        }
        for feature_id, prefecture_code, properties, geojson in rows
    ]

    total: int | None = None
    if truncated:
        count_statement = select(func.count()).select_from(statement.order_by(None).subquery())
        total = session.scalar(count_statement)

    return FeatureCollection(features=features, truncated=truncated, total_in_bbox=total)


__all__ = ["get_layer_config", "layer_features_geojson"]
