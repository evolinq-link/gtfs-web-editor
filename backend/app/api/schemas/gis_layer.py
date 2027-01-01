"""GIS分析レイヤ(Basicプラン向け)のスキーマ。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from app.models.gis_layer import GIS_LAYER_TYPES

GisLayerType = Literal[
    "population_mesh",
    "school",
    "medical_facility",
    "land_price_public",
    "land_price_prefectural",
    "elevation_slope_mesh",
    "station_ridership",
]
GisImportBatchStatus = Literal["processing", "completed", "failed"]
GisImportBatchSource = Literal["upload", "api"]

assert set(get_args(GisLayerType)) == set(GIS_LAYER_TYPES)


class GisImportBatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    layer_type: GisLayerType
    prefecture_code: str
    source: GisImportBatchSource
    source_filename: str
    status: GisImportBatchStatus
    row_count: int
    error_message: str | None
    created_at: datetime
    created_by: int | None


class GisFetchRequest(BaseModel):
    """`POST /api/gis-layers/imports/fetch` の入力(不動産情報ライブラリからの自動取得)。"""

    layer_type: GisLayerType
    prefecture_code: str = Field(min_length=2, max_length=2, description="JIS X0401(01〜47)")
    year: int | None = Field(
        default=None, description="地価公示・地価調査のみ必須。それ以外は無視される"
    )


# -----------------------------------------------------------------------------
# Project 単位の表示設定
# -----------------------------------------------------------------------------
class GisLayerBBox(BaseModel):
    min_lon: float = Field(ge=-180, le=180)
    min_lat: float = Field(ge=-90, le=90)
    max_lon: float = Field(ge=-180, le=180)
    max_lat: float = Field(ge=-90, le=90)


class ProjectGisLayerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    layer_type: GisLayerType
    enabled: bool
    prefecture_codes: list[str]
    bbox: GisLayerBBox | None
    updated_at: datetime | None = None


class ProjectGisLayerUpdate(BaseModel):
    enabled: bool
    prefecture_codes: list[str] = Field(default_factory=list)
    bbox: GisLayerBBox | None = Field(
        default=None, description="メッシュ系(population_mesh/elevation_slope_mesh)のみ意味を持つ"
    )


__all__ = [
    "GisFetchRequest",
    "GisImportBatchRead",
    "GisImportBatchSource",
    "GisImportBatchStatus",
    "GisLayerBBox",
    "GisLayerType",
    "ProjectGisLayerRead",
    "ProjectGisLayerUpdate",
]
