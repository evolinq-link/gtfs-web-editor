"""バス停時刻表（コミュニティバス向け機能）。

**停留所を通る便を、方向・運行日パターンごとに時・分の表へまとめる。**
`stop_times` は数百万行になりうるため（設計書 D-10）、常に `stop_pk` の索引
（`ix_stop_times_stop_pk_trip_pk`）で絞り込み、Dataset 全体を読まない。1 停留所を
通る便数は現実的な件数（多くて数百）に収まるため、以降の集計は Python 側で
行ってよい。

## 運行日パターンのラベル

`calendar.txt` の曜日フラグから「平日」「土曜」「日曜」等を導く。祝日 API
（`holiday_service`）を経由した実日付での判定はしない — 判定には具体的な
基準日が要り、時刻表は特定の日ではなく「いつも」の運行パターンを示す表示
だからである。`calendar_dates.txt` のみで運行する便（臨時便）は「個別日程」
として区別だけ示す。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from app.errors import NotFoundError, ValidationError
from app.gtfs.gtfs_time import format_time
from app.models.dataset import Dataset
from app.models.gtfs.core import Calendar, Route, Service, Stop, StopTime, Trip
from app.models.gtfs.optional import Frequency

DAY_NAMES = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_DAY_LABELS_JA = {
    "monday": "月",
    "tuesday": "火",
    "wednesday": "水",
    "thursday": "木",
    "friday": "金",
    "saturday": "土",
    "sunday": "日",
}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")


@dataclass(slots=True)
class Departure:
    minute: int
    trip_pk: int
    note_symbol: str | None = None


@dataclass(slots=True)
class HourBlock:
    hour: int
    departures: list[Departure] = field(default_factory=list)


@dataclass(frozen=True, order=True, slots=True)
class HeadwayPeriod:
    start_time: str
    end_time: str
    headway_secs: int


def period_label(period: HeadwayPeriod) -> str:
    minutes, seconds = divmod(period.headway_secs, 60)
    interval = f"{minutes}分" if minutes else ""
    if seconds:
        interval += f"{seconds}秒"
    return f"{period.start_time}〜{period.end_time}　{interval}間隔"


@dataclass(slots=True)
class DayPattern:
    label: str
    service_pks: list[int]
    hours: list[HourBlock]
    headways: list[HeadwayPeriod] = field(default_factory=list)


@dataclass(slots=True)
class TimetableNote:
    symbol: str
    text: str


@dataclass(slots=True)
class RouteDirectionGroup:
    group_key: str
    route_pks: list[int]
    route_short_name: str | None
    route_long_name: str | None
    # **`_route_identity` の結果をそのまま持つ。** 表示名が両方とも空の
    # フィードでも、`route_id` があれば「路線不明」より意味のある表示にする
    route_display_name: str | None
    direction_id: int | None
    headsign: str | None
    day_patterns: list[DayPattern]
    notes: list[TimetableNote]


@dataclass(slots=True)
class StopTimetable:
    stop_pk: int
    stop_id: str
    stop_name: str | None
    groups: list[RouteDirectionGroup]


def day_pattern_label(calendar: Calendar | None) -> str:
    """曜日フラグから表示ラベルを決める。**基準日を使わない。**"""
    if calendar is None:
        return "個別日程"

    flags = {day: bool(getattr(calendar, day)) for day in DAY_NAMES}
    if all(flags.values()):
        return "毎日"
    if all(flags[d] for d in _WEEKDAYS) and not flags["saturday"] and not flags["sunday"]:
        return "平日"
    active = [day for day in DAY_NAMES if flags[day]]
    if active == ["saturday"]:
        return "土曜"
    if active == ["sunday"]:
        return "日曜"
    if set(active) == {"saturday", "sunday"}:
        return "土曜・日曜"
    if not active:
        return "運行なし"
    return "・".join(_DAY_LABELS_JA[day] for day in active)


def _route_identity(route: Route | None) -> str | None:
    """路線の表示上の識別子。**`route_pk` ではなくこれでグループ化する。**

    GTFS-JP のフィードには、1 本の路線を「便・系統ごとに別の route_id」で
    登録しているものがある（例: 系統000526〜000532がすべて同じ
    `route_long_name`「新幹線市街地線」を持つ）。`route_pk`（内部 ID）で
    グループ化すると、利用者には同じ路線に見えるものが便ごとにバラバラの
    表になってしまう。表示名（`route_short_name` / `route_long_name`）が
    同じなら同じ路線として扱う。
    """
    if route is None:
        return None
    return route.route_short_name or route.route_long_name or route.route_id


def get_stop_timetable(session: Session, dataset: Dataset, stop_pk: int) -> StopTimetable:
    """1 停留所の時刻表を組み立てる。"""
    stop = session.get(Stop, stop_pk)
    if stop is None or stop.dataset_id != dataset.id:
        raise NotFoundError("停留所が見つかりません。")

    statement = (
        select(StopTime, Trip, Route, Service, Calendar)
        .join(Trip, StopTime.trip_pk == Trip.pk)
        .outerjoin(Route, Trip.route_pk == Route.pk)
        .outerjoin(Service, Trip.service_pk == Service.pk)
        .outerjoin(Calendar, Calendar.service_pk == Service.pk)
        .where(
            StopTime.stop_pk == stop_pk,
            Trip.dataset_id == dataset.id,
            # pickup_type = 1（乗車不可）だけ除く。NULL は既定値 0（乗車可）扱い
            or_(StopTime.pickup_type.is_(None), StopTime.pickup_type != 1),
        )
    )
    rows = session.execute(statement).all()

    first_stop = aliased(StopTime)
    first_departure = (
        select(first_stop.departure_time)
        .where(first_stop.trip_pk == Frequency.trip_pk)
        .order_by(first_stop.stop_sequence)
        .limit(1)
        .correlate(Frequency)
        .scalar_subquery()
    )
    frequency_rows = session.execute(
        select(Frequency, first_departure).where(
            Frequency.trip_pk.in_(statement.with_only_columns(Trip.pk))
        )
    )
    by_trip: dict[int, list[tuple[Frequency, int | None]]] = defaultdict(list)
    for frequency, first_seconds in frequency_rows:
        by_trip[frequency.trip_pk].append((frequency, first_seconds))
    expanded_count = 0

    # (路線の表示名, direction_id) → (service_pk) → 分・trip・記号 のリスト。
    # **`route_pk` ではなく表示名でまとめる**（`_route_identity` 参照）
    buckets: dict[tuple[str | None, int | None], dict[str, Any]] = {}

    for stop_time, trip, route, service, calendar in rows:
        seconds = stop_time.departure_time
        if seconds is None:
            seconds = stop_time.arrival_time
        if seconds is None:
            continue  # 両方欠落した行は表に出せない

        bucket_key = (_route_identity(route), trip.direction_id)
        group = buckets.setdefault(
            bucket_key,
            {
                "route_pks": set(),
                "route_short_name": None,
                "route_long_name": None,
                "direction_id": trip.direction_id,
                "headsigns": Counter(),
                "notes": {},
                "by_service": {},
            },
        )
        if route is not None:
            group["route_pks"].add(route.pk)
            group["route_short_name"] = group["route_short_name"] or route.route_short_name
            group["route_long_name"] = group["route_long_name"] or route.route_long_name
        if trip.trip_headsign:
            group["headsigns"][trip.trip_headsign] += 1
        if trip.jp_trip_desc_symbol and trip.jp_trip_desc:
            group["notes"][trip.jp_trip_desc_symbol] = trip.jp_trip_desc

        service_key = service.pk if service else None
        per_service = group["by_service"].setdefault(
            service_key,
            {"calendar": calendar, "departures": [], "headways": []},
        )
        frequencies = by_trip.get(trip.pk)
        departures = per_service["departures"]
        if not frequencies:
            hour, minute = divmod(seconds // 60, 60)
            departures.append((hour, minute, trip.pk, trip.jp_trip_desc_symbol))
            continue
        for frequency, first_seconds in frequencies:
            if first_seconds is None or seconds < first_seconds:
                continue
            offset = seconds - first_seconds
            start = frequency.start_time + offset
            end = frequency.end_time + offset
            interval = frequency.headway_secs
            if interval <= 0 or end <= start:
                continue
            if frequency.exact_times != 1:
                per_service["headways"].append(
                    HeadwayPeriod(format_time(start), format_time(end), interval)
                )
                continue
            scheduled_times = range(start, end, interval)
            expanded_count += len(scheduled_times)
            if expanded_count > 100_000:
                raise ValidationError(
                    "頻度運行の展開が10万件を超えます。運行時間帯と運行間隔を確認してください。"
                )
            for departure in scheduled_times:
                hour, minute = divmod(departure // 60, 60)
                departures.append((hour, minute, trip.pk, trip.jp_trip_desc_symbol))

    groups: list[RouteDirectionGroup] = []
    for (identity, direction_id), data in buckets.items():
        headsign = data["headsigns"].most_common(1)[0][0] if data["headsigns"] else None

        # 同じラベル（例: 平日）の service を 1 つの日パターンへまとめる。
        # 同じ曜日構成の service_id が複数あるフィード（分割入力）を想定する
        merged: dict[str, dict[str, Any]] = {}
        for service_pk, per_service in data["by_service"].items():
            label = day_pattern_label(per_service["calendar"])
            slot = merged.setdefault(label, {"service_pks": [], "hours": {}, "headways": set()})
            slot["headways"].update(per_service["headways"])
            if service_pk is not None:
                slot["service_pks"].append(service_pk)
            for hour, minute, trip_pk, symbol in per_service["departures"]:
                slot["hours"].setdefault(hour, []).append((minute, trip_pk, symbol))

        day_patterns: list[DayPattern] = []
        for label, slot in merged.items():
            hours = [
                HourBlock(
                    hour=hour,
                    departures=[
                        Departure(minute=minute, trip_pk=trip_pk, note_symbol=symbol)
                        for minute, trip_pk, symbol in sorted(entries)
                    ],
                )
                for hour, entries in sorted(slot["hours"].items())
            ]
            day_patterns.append(
                DayPattern(
                    label=label,
                    service_pks=sorted(slot["service_pks"]),
                    hours=hours,
                    headways=sorted(slot["headways"]),
                )
            )
        # 表示順を安定させる（平日 → 土曜 → 日曜 → その他）
        order = {"平日": 0, "土曜": 1, "日曜": 2, "土曜・日曜": 3, "毎日": 4}
        day_patterns.sort(key=lambda item: (order.get(item.label, 5), item.label))

        notes = [
            TimetableNote(symbol=symbol, text=text)
            for symbol, text in sorted(data["notes"].items())
        ]

        # 制御文字を区切りにする。路線名・方向のどちらにも現れない文字にして、
        # 異なる組が同じ文字列に化ける事故を避ける
        direction_part = str(direction_id) if direction_id is not None else ""
        group_key = f"{identity or ''}\x1f{direction_part}"
        groups.append(
            RouteDirectionGroup(
                group_key=group_key,
                route_pks=sorted(data["route_pks"]),
                route_short_name=data["route_short_name"],
                route_long_name=data["route_long_name"],
                route_display_name=identity,
                direction_id=direction_id,
                headsign=headsign,
                day_patterns=day_patterns,
                notes=notes,
            )
        )

    groups.sort(
        key=lambda g: (g.route_short_name or "", g.route_long_name or "", g.direction_id or 0)
    )

    return StopTimetable(
        stop_pk=stop.pk,
        stop_id=stop.stop_id,
        stop_name=stop.stop_name,
        groups=groups,
    )


__all__ = [
    "DayPattern",
    "Departure",
    "HourBlock",
    "RouteDirectionGroup",
    "StopTimetable",
    "TimetableNote",
    "day_pattern_label",
    "get_stop_timetable",
]
