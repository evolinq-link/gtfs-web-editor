"""GIS分析レイヤ テストの補助。

実データ（学校・医療機関等）は用意できないため、geopandas 自身で小さな
Shapefile を書き出し、それを ZIP 化してテストに使う
（`GisFeature`/`gis_import_service` の受入テストと同じ考え方）。
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

_DEFAULT_POINTS: list[BaseGeometry] = [Point(137.20, 36.70), Point(137.21, 36.71)]
_DEFAULT_POLYGONS: list[BaseGeometry] = [
    Polygon([(137.20, 36.70), (137.21, 36.70), (137.21, 36.71), (137.20, 36.71)]),
    Polygon([(137.30, 36.80), (137.31, 36.80), (137.31, 36.81), (137.30, 36.81)]),
]


def shapefile_zip_bytes(
    *,
    geometry_kind: str = "point",
    geometries: list[BaseGeometry] | None = None,
    properties: list[dict[str, Any]] | None = None,
    crs: str | None = "EPSG:4326",
    include_prj: bool = True,
    stem: str = "layer",
) -> bytes:
    """小さな Shapefile 一式(.shp/.shx/.dbf/.prj)を含む ZIP を作る。"""
    if geometries is None:
        geometries = _DEFAULT_POINTS if geometry_kind == "point" else _DEFAULT_POLYGONS
    props = properties or [{"name": f"item-{i}"} for i in range(len(geometries))]

    gdf = gpd.GeoDataFrame(props, geometry=geometries, crs=crs)

    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        shp_path = directory / f"{stem}.shp"
        gdf.to_file(shp_path)

        if not include_prj:
            (directory / f"{stem}.prj").unlink(missing_ok=True)

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(directory.iterdir()):
                if path.is_file():
                    archive.write(path, path.name)
        return buffer.getvalue()
