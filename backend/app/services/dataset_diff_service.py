"""改正差分表示（コミュニティバス向け機能）。

**2 つの Dataset を比べて「何が変わったか」を見せる。** 既存の
`diff_service`（監査ログから差分を組み立て、別 Dataset へ再適用する仕組み）
とは目的が違う。コミュニティバスの改正は「新しい時刻表一式を新しい
Dataset として取り込む」運用が多く、編集履歴を共有しない 2 つの Dataset を
比較したい場面が生じる（`diff_service` は同一 Dataset の編集履歴が前提）。

## 2 つの判断

**1. 自然キーで突き合わせる。** 内部 pk は Dataset ごとに振り直されるため、
同じ路線・同じ便でも pk は一致しない。`route_id` / `stop_id` / `trip_id` で
対応づける（`diff_service` と同じ考え方）。

**2. `stop_times` は行を読み込まない。** 数百万行になりうるため（設計書
D-10）、便ごとに `array_agg` で 1 本の署名（停留所・時刻の並び）へ集約する
クエリを SQL 側で実行し、結果は便の数だけ返る。実際にどう変わったかの
詳細（before/after の行）が要るときだけ、その便 1 件ぶんを
`trip_stop_times_diff` で取りに行く。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.gtfs.gtfs_time import format_date, format_time
from app.models.dataset import Dataset
from app.models.gtfs.core import Calendar, CalendarDate, Route, Service, Stop, StopTime, Trip
from app.services.timetable_service import day_pattern_label

# 一覧に出す件数の上限。改正で大量に入れ替わったフィードでも応答を保つ
# （`truncated` で「もっとある」ことを伝える）。
ROW_LIMIT = 200


@dataclass(slots=True)
class FieldChange:
    field: str
    before: Any
    after: Any


@dataclass(slots=True)
class RowDiff:
    key: str
    label: str | None
    changes: list[FieldChange] = field(default_factory=list)


@dataclass(slots=True)
class TableDiff:
    table: str
    added: list[RowDiff]
    removed: list[RowDiff]
    changed: list[RowDiff]
    unchanged_count: int
    truncated: bool


@dataclass(slots=True)
class DatasetComparison:
    base_dataset_id: int
    target_dataset_id: int
    tables: list[TableDiff]


def _diff_rows(
    table: str,
    base: dict[str, dict[str, Any]],
    target: dict[str, dict[str, Any]],
    *,
    labels: dict[str, str | None] | None = None,
) -> TableDiff:
    """自然キーの辞書 2 つから added/removed/changed を作る共通処理。"""
    labels = labels or {}
    base_keys = set(base)
    target_keys = set(target)

    added_keys = sorted(target_keys - base_keys)
    removed_keys = sorted(base_keys - target_keys)
    common_keys = sorted(base_keys & target_keys)

    changed: list[RowDiff] = []
    unchanged = 0
    for key in common_keys:
        before_row = base[key]
        after_row = target[key]
        changes = [
            FieldChange(field=name, before=before_row[name], after=after_row[name])
            for name in before_row
            if before_row[name] != after_row[name]
        ]
        if changes:
            changed.append(RowDiff(key=key, label=labels.get(key), changes=changes))
        else:
            unchanged += 1

    truncated = (
        len(added_keys) > ROW_LIMIT or len(removed_keys) > ROW_LIMIT or len(changed) > ROW_LIMIT
    )
    return TableDiff(
        table=table,
        added=[RowDiff(key=k, label=labels.get(k)) for k in added_keys[:ROW_LIMIT]],
        removed=[RowDiff(key=k, label=labels.get(k)) for k in removed_keys[:ROW_LIMIT]],
        changed=changed[:ROW_LIMIT],
        unchanged_count=unchanged,
        truncated=truncated,
    )


def _load_routes(session: Session, dataset_id: int) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        select(
            Route.route_id,
            Route.route_short_name,
            Route.route_long_name,
            Route.route_type,
            Route.route_color,
        ).where(Route.dataset_id == dataset_id)
    ).all()
    return {
        row.route_id: {
            "route_short_name": row.route_short_name,
            "route_long_name": row.route_long_name,
            "route_type": row.route_type,
            "route_color": row.route_color,
        }
        for row in rows
    }


def _compare_routes(session: Session, base_dataset_id: int, target_dataset_id: int) -> TableDiff:
    base = _load_routes(session, base_dataset_id)
    target = _load_routes(session, target_dataset_id)
    labels = {
        key: data.get("route_short_name") or data.get("route_long_name")
        for key, data in {**base, **target}.items()
    }
    return _diff_rows("routes", base, target, labels=labels)


def _load_stops(session: Session, dataset_id: int) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        select(
            Stop.stop_id,
            Stop.stop_name,
            Stop.stop_lat,
            Stop.stop_lon,
            Stop.location_type,
        ).where(Stop.dataset_id == dataset_id)
    ).all()
    return {
        row.stop_id: {
            "stop_name": row.stop_name,
            "stop_lat": row.stop_lat,
            "stop_lon": row.stop_lon,
            "location_type": row.location_type,
        }
        for row in rows
    }


def _compare_stops(session: Session, base_dataset_id: int, target_dataset_id: int) -> TableDiff:
    base = _load_stops(session, base_dataset_id)
    target = _load_stops(session, target_dataset_id)
    labels = {key: data.get("stop_name") for key, data in {**base, **target}.items()}
    return _diff_rows("stops", base, target, labels=labels)


def _load_services(session: Session, dataset_id: int) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        select(Service.service_id, Service.pk, Calendar)
        .outerjoin(Calendar, Calendar.service_pk == Service.pk)
        .where(Service.dataset_id == dataset_id)
    ).all()
    date_rows = session.execute(
        select(Service.service_id, CalendarDate.date, CalendarDate.exception_type)
        .join(CalendarDate, CalendarDate.service_pk == Service.pk)
        .where(Service.dataset_id == dataset_id)
        .order_by(Service.service_id, CalendarDate.date)
    ).all()
    exceptions: dict[str, list[str]] = {}
    for service_id, day, exception_type in date_rows:
        exceptions.setdefault(service_id, []).append(f"{format_date(day)}:{int(exception_type)}")
    return {
        service_id: {
            "day_pattern": day_pattern_label(calendar),
            "start_date": format_date(calendar.start_date) if calendar else "",
            "end_date": format_date(calendar.end_date) if calendar else "",
            "calendar_dates": exceptions.get(service_id, []),
        }
        for service_id, _pk, calendar in rows
    }


def _compare_services(session: Session, base_dataset_id: int, target_dataset_id: int) -> TableDiff:
    base = _load_services(session, base_dataset_id)
    target = _load_services(session, target_dataset_id)
    return _diff_rows("services", base, target)


def _trip_signatures(session: Session, dataset_id: int) -> dict[str, list[str]]:
    """便ごとの停車時刻の署名。**stop_times を行として読み込まない。**

    `array_agg` で 1 便ぶんの署名を SQL 側で作る。返るのは便の数だけの
    行であり、停車の行数（数百万）には比例しない。
    """
    item_expr = func.concat_ws(
        ",",
        func.coalesce(Stop.stop_id, StopTime.raw_stop_id, ""),
        cast(StopTime.arrival_time, String),
        cast(StopTime.departure_time, String),
        cast(StopTime.stop_headsign, String),
        cast(StopTime.pickup_type, String),
        cast(StopTime.drop_off_type, String),
        cast(StopTime.continuous_pickup, String),
        cast(StopTime.continuous_drop_off, String),
        cast(StopTime.shape_dist_traveled, String),
        cast(StopTime.timepoint, String),
    )
    signature = func.array_agg(aggregate_order_by(item_expr, StopTime.stop_sequence))

    rows = session.execute(
        select(Trip.trip_id, signature)
        .join(StopTime, StopTime.trip_pk == Trip.pk)
        .outerjoin(Stop, StopTime.stop_pk == Stop.pk)
        .where(Trip.dataset_id == dataset_id)
        .group_by(Trip.pk, Trip.trip_id)
    ).all()
    return {trip_id: list(sig) for trip_id, sig in rows}


def _load_trips(session: Session, dataset_id: int) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        select(
            Trip.trip_id,
            Route.route_id,
            Service.service_id,
            Trip.trip_headsign,
            Trip.direction_id,
        )
        .outerjoin(Route, Trip.route_pk == Route.pk)
        .outerjoin(Service, Trip.service_pk == Service.pk)
        .where(Trip.dataset_id == dataset_id)
    ).all()
    return {
        row.trip_id: {
            "route_id": row.route_id,
            "service_id": row.service_id,
            "trip_headsign": row.trip_headsign,
            "direction_id": row.direction_id,
        }
        for row in rows
    }


def _compare_trips(session: Session, base_dataset_id: int, target_dataset_id: int) -> TableDiff:
    base = _load_trips(session, base_dataset_id)
    target = _load_trips(session, target_dataset_id)
    base_sig = _trip_signatures(session, base_dataset_id)
    target_sig = _trip_signatures(session, target_dataset_id)

    # 停車時刻の署名を通常の比較列と同じ形へ混ぜる。**キー名を列名と衝突
    # させない**（GTFS に "stop_times" という列は無い）。
    for trip_id, data in base.items():
        data["stop_times"] = base_sig.get(trip_id, [])
    for trip_id, data in target.items():
        data["stop_times"] = target_sig.get(trip_id, [])

    labels = {key: data.get("trip_headsign") for key, data in {**base, **target}.items()}
    return _diff_rows("trips", base, target, labels=labels)


def compare_datasets(
    session: Session, base_dataset: Dataset, target_dataset: Dataset
) -> DatasetComparison:
    """`base_dataset`（改正前）と `target_dataset`（改正後）を比べる。"""
    return DatasetComparison(
        base_dataset_id=base_dataset.id,
        target_dataset_id=target_dataset.id,
        tables=[
            _compare_routes(session, base_dataset.id, target_dataset.id),
            _compare_stops(session, base_dataset.id, target_dataset.id),
            _compare_services(session, base_dataset.id, target_dataset.id),
            _compare_trips(session, base_dataset.id, target_dataset.id),
        ],
    )


@dataclass(slots=True)
class StopTimeRow:
    stop_sequence: int
    stop_id: str | None
    raw_stop_id: str | None
    stop_name: str | None
    arrival_time: str
    departure_time: str


@dataclass(slots=True)
class TripStopTimesDiff:
    trip_id: str
    base: list[StopTimeRow]
    target: list[StopTimeRow]


def _trip_stop_time_rows(session: Session, dataset_id: int, trip_id: str) -> list[StopTimeRow]:
    rows = session.execute(
        select(
            StopTime.stop_sequence,
            Stop.stop_id,
            StopTime.raw_stop_id,
            Stop.stop_name,
            StopTime.arrival_time,
            StopTime.departure_time,
        )
        .join(Trip, StopTime.trip_pk == Trip.pk)
        .outerjoin(Stop, StopTime.stop_pk == Stop.pk)
        .where(Trip.dataset_id == dataset_id, Trip.trip_id == trip_id)
        .order_by(StopTime.stop_sequence)
    ).all()
    return [
        StopTimeRow(
            stop_sequence=row.stop_sequence,
            stop_id=row.stop_id,
            raw_stop_id=row.raw_stop_id,
            stop_name=row.stop_name,
            arrival_time=format_time(row.arrival_time),
            departure_time=format_time(row.departure_time),
        )
        for row in rows
    ]


def trip_stop_times_diff(
    session: Session, base_dataset: Dataset, target_dataset: Dataset, trip_id: str
) -> TripStopTimesDiff:
    """1 便ぶんの停車時刻を、改正前後で並べて返す（詳細ドリルダウン用）。

    **この便 1 件だけを読む。** `compare_datasets` は署名で「変わったか」
    だけを見るため、実際の時刻を見せるにはここで初めて行を読みに行く。
    """
    base_rows = _trip_stop_time_rows(session, base_dataset.id, trip_id)
    target_rows = _trip_stop_time_rows(session, target_dataset.id, trip_id)
    if not base_rows and not target_rows:
        raise NotFoundError(f"便 {trip_id} が両方の Dataset にありません。")
    return TripStopTimesDiff(trip_id=trip_id, base=base_rows, target=target_rows)


__all__ = [
    "DatasetComparison",
    "FieldChange",
    "RowDiff",
    "StopTimeRow",
    "TableDiff",
    "TripStopTimesDiff",
    "compare_datasets",
    "trip_stop_times_diff",
]
