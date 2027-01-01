"""バス停時刻表・マイ時刻表の応答モデル。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.services.timetable_service import StopTimetable


class DepartureRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    minute: int
    trip_pk: int
    note_symbol: str | None


class HourBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    hour: int
    departures: list[DepartureRead]


class HeadwayPeriodRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    start_time: str
    end_time: str
    headway_secs: int


class DayPatternRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    label: str
    service_pks: list[int]
    hours: list[HourBlockRead]
    headways: list[HeadwayPeriodRead]


class TimetableNoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    symbol: str
    text: str


class RouteDirectionGroupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    group_key: str
    route_pks: list[int]
    route_short_name: str | None
    route_long_name: str | None
    route_display_name: str | None
    direction_id: int | None
    headsign: str | None
    day_patterns: list[DayPatternRead]
    notes: list[TimetableNoteRead]


class StopTimetableRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    stop_pk: int
    stop_id: str
    stop_name: str | None
    groups: list[RouteDirectionGroupRead]

    @classmethod
    def from_domain(cls, timetable: StopTimetable) -> StopTimetableRead:
        return cls.model_validate(timetable)


class MyTimetableItemRequest(BaseModel):
    """マイ時刻表の 1 区画。既存の `RouteDirectionGroupRead` から選ばれたもの。

    **`group_key` で区画を指定する。** `route_pk` は同じ路線名の便が複数の
    `route_id` に分かれているフィードでは 1 対 1 に定まらない
    （`timetable_service._route_identity` 参照）。
    """

    stop_pk: int
    group_key: str


class MyTimetableRequest(BaseModel):
    title: str = Field(default="マイ時刻表", min_length=1, max_length=100)
    items: list[MyTimetableItemRequest] = Field(min_length=1, max_length=20)


__all__ = [
    "DayPatternRead",
    "DepartureRead",
    "HourBlockRead",
    "MyTimetableItemRequest",
    "MyTimetableRequest",
    "RouteDirectionGroupRead",
    "StopTimetableRead",
    "TimetableNoteRead",
]
