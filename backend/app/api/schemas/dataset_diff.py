"""改正差分（Dataset 同士の比較）の応答モデル。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class FieldChangeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    field: str
    before: Any
    after: Any


class RowDiffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str | None
    changes: list[FieldChangeRead]


class TableDiffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    table: str
    added: list[RowDiffRead]
    removed: list[RowDiffRead]
    changed: list[RowDiffRead]
    unchanged_count: int
    truncated: bool


class DatasetComparisonRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    base_dataset_id: int
    target_dataset_id: int
    tables: list[TableDiffRead]


class StopTimeRowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    stop_sequence: int
    stop_id: str | None
    raw_stop_id: str | None = None
    stop_name: str | None
    arrival_time: str
    departure_time: str


class TripStopTimesDiffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trip_id: str
    base: list[StopTimeRowRead]
    target: list[StopTimeRowRead]


__all__ = [
    "DatasetComparisonRead",
    "FieldChangeRead",
    "RowDiffRead",
    "StopTimeRowRead",
    "TableDiffRead",
    "TripStopTimesDiffRead",
]
