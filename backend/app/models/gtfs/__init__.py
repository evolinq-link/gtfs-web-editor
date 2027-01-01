"""GTFS Static のモデル。"""

from __future__ import annotations

from app.models.gtfs.base import GtfsBase
from app.models.gtfs.core import (
    Agency,
    Calendar,
    CalendarDate,
    Route,
    Service,
    Shape,
    ShapePoint,
    Stop,
    StopTime,
    Trip,
)
from app.models.gtfs.jp import JpAgencyInfo, JpOffice, JpPattern, JpRouteInfo
from app.models.gtfs.optional import (
    Attribution,
    FareAttribute,
    FareRule,
    FeedInfo,
    Frequency,
    Level,
    License,
    Pathway,
    Transfer,
    Translation,
)

__all__ = [
    "Agency",
    "Attribution",
    "Calendar",
    "CalendarDate",
    "FareAttribute",
    "FareRule",
    "FeedInfo",
    "Frequency",
    "GtfsBase",
    "JpAgencyInfo",
    "JpOffice",
    "JpPattern",
    "JpRouteInfo",
    "Level",
    "License",
    "Pathway",
    "Route",
    "Service",
    "Shape",
    "ShapePoint",
    "Stop",
    "StopTime",
    "Transfer",
    "Translation",
    "Trip",
]
