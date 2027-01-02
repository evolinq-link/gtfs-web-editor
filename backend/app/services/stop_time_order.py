"""停車順に対する時刻の前後関係を書き込み時に検証する。

GTFS では同じ便の停車を `stop_sequence` の昇順に見たとき、前の停車の出発時刻が
次の停車の到着時刻より後になってはいけない。取り込みでは壊れた原本も残すが、
画面からの編集ではその場で直せるよう、保存前に拒否する（要件11 / 18）。

比較規則は Validation の `STOP_TIME_DECREASING`（`rules_logical.py`）と揃える。

  - 到着が空欄なら出発を使う
  - 出発が空欄なら到着を使う
  - どちらも空欄の行は比較を飛ばす（両方 NULL の隣接行は判定しない）
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ValidationError
from app.gtfs.gtfs_time import format_time
from app.models.gtfs.core import StopTime


def effective_arrival(arrival: int | None, departure: int | None) -> int | None:
    """到着時刻。空欄なら出発時刻を使う（Validation と同じ規則）。"""
    return arrival if arrival is not None else departure


def effective_departure(departure: int | None, arrival: int | None) -> int | None:
    """出発時刻。空欄なら到着時刻を使う（Validation と同じ規則）。"""
    return departure if departure is not None else arrival


def _decreasing_error(
    *,
    message: str,
    field: str,
    stop_sequence: int,
    arrival: int,
    previous_sequence: int,
    previous_departure: int,
    **extra: object,
) -> ValidationError:
    return ValidationError(
        message,
        details={
            "field": field,
            "violation": "STOP_TIME_DECREASING",
            "stop_sequence": int(stop_sequence),
            "arrival_time": format_time(arrival),
            "previous_stop_sequence": int(previous_sequence),
            "previous_departure_time": format_time(previous_departure),
            **extra,
        },
    )


def check_span(
    *,
    arrival: int | None,
    departure: int | None,
    field: str = "departure_time",
    **extra: object,
) -> None:
    """1 行の中で到着 ≦ 出発になっているか。"""
    if arrival is None or departure is None:
        return
    if departure < arrival:
        raise ValidationError(
            "出発時刻は到着時刻以降にしてください。",
            details={
                "field": field,
                "arrival_time": format_time(arrival),
                "departure_time": format_time(departure),
                **extra,
            },
        )


def check_sequence_order(
    rows: Iterable[tuple[int, int | None, int | None]],
    *,
    field: str = "arrival_time",
) -> None:
    """(stop_sequence, arrival, departure) の並びが時刻と矛盾しないか。"""
    previous_sequence: int | None = None
    previous_departure: int | None = None
    for sequence, arrival, departure in rows:
        arrive = effective_arrival(arrival, departure)
        depart = effective_departure(departure, arrival)
        if arrive is not None and previous_departure is not None and arrive < previous_departure:
            assert previous_sequence is not None
            raise _decreasing_error(
                message=(
                    f"停車順 {sequence} の到着時刻 {format_time(arrive)} が、"
                    f"前の停車（順 {previous_sequence}）の出発時刻 "
                    f"{format_time(previous_departure)} より前です。"
                ),
                field=field,
                stop_sequence=sequence,
                arrival=arrive,
                previous_sequence=previous_sequence,
                previous_departure=previous_departure,
                departure_time=format_time(departure),
            )
        previous_sequence = sequence
        previous_departure = depart


def _neighbor(
    session: Session, trip_pk: int, sequence: int, *, previous: bool
) -> tuple[int, int | None, int | None] | None:
    condition = StopTime.stop_sequence < sequence if previous else StopTime.stop_sequence > sequence
    order = StopTime.stop_sequence.desc() if previous else StopTime.stop_sequence.asc()
    row = session.execute(
        select(StopTime.stop_sequence, StopTime.arrival_time, StopTime.departure_time)
        .where(StopTime.trip_pk == trip_pk, condition)
        .order_by(order)
        .limit(1)
    ).first()
    if row is None:
        return None
    return int(row[0]), row[1], row[2]


def check_against_neighbors(
    session: Session,
    *,
    trip_pk: int,
    sequence: int,
    arrival: int | None,
    departure: int | None,
    field_arrival: str = "arrival_time",
    field_departure: str = "departure_time",
    next_shift_seconds: int = 0,
) -> None:
    """この停車と前後の停車の時刻が矛盾しないか。

    `next_shift_seconds` は後続停車も同じだけずらす操作（Trip Editor の
    「以降の停車も追従」）の検証に使う。次の 1 件だけをずらした値で比べれば
    十分である — 後続どうしの間隔は同じだけ動くので変わらない。
    """
    arrive = effective_arrival(arrival, departure)
    depart = effective_departure(departure, arrival)

    previous = _neighbor(session, trip_pk, sequence, previous=True)
    if previous is not None:
        previous_sequence, previous_arrival, previous_departure_raw = previous
        previous_departure = effective_departure(previous_departure_raw, previous_arrival)
        if arrive is not None and previous_departure is not None and arrive < previous_departure:
            raise _decreasing_error(
                message=(
                    f"停車順 {sequence} の到着時刻 {format_time(arrive)} が、"
                    f"前の停車（順 {previous_sequence}）の出発時刻 "
                    f"{format_time(previous_departure)} より前です。"
                ),
                field=field_arrival,
                stop_sequence=sequence,
                arrival=arrive,
                previous_sequence=previous_sequence,
                previous_departure=previous_departure,
                departure_time=format_time(departure),
            )

    following = _neighbor(session, trip_pk, sequence, previous=False)
    if following is not None:
        next_sequence, next_arrival_raw, next_departure_raw = following
        if next_shift_seconds:
            next_arrival_raw = (
                None if next_arrival_raw is None else next_arrival_raw + next_shift_seconds
            )
            next_departure_raw = (
                None if next_departure_raw is None else next_departure_raw + next_shift_seconds
            )
        next_arrival = effective_arrival(next_arrival_raw, next_departure_raw)
        if depart is not None and next_arrival is not None and next_arrival < depart:
            # 次の停車の到着が、この停車の出発より前にある。入力した列を指す
            raise _decreasing_error(
                message=(
                    f"停車順 {sequence} の出発時刻 {format_time(depart)} が、"
                    f"次の停車（順 {next_sequence}）の到着時刻 "
                    f"{format_time(next_arrival)} より後です。"
                ),
                field=field_departure,
                stop_sequence=next_sequence,
                arrival=next_arrival,
                previous_sequence=sequence,
                previous_departure=depart,
                departure_time=format_time(depart),
            )


def check_shift_boundary(
    session: Session,
    *,
    trip_pk: int,
    after_stop_sequence: int,
    delta_seconds: int,
) -> None:
    """途中から後ろだけをシフトしたとき、境界の前後が逆行しないか。"""
    previous = _neighbor(session, trip_pk, after_stop_sequence + 1, previous=True)
    following = _neighbor(session, trip_pk, after_stop_sequence, previous=False)
    if previous is None or following is None:
        return

    previous_sequence, previous_arrival, previous_departure_raw = previous
    previous_departure = effective_departure(previous_departure_raw, previous_arrival)
    next_sequence, next_arrival_raw, next_departure_raw = following
    next_arrival = effective_arrival(
        None if next_arrival_raw is None else next_arrival_raw + delta_seconds,
        None if next_departure_raw is None else next_departure_raw + delta_seconds,
    )
    if (
        previous_departure is not None
        and next_arrival is not None
        and next_arrival < previous_departure
    ):
        raise _decreasing_error(
            message=(
                f"シフト後の停車（順 {next_sequence}）の到着時刻 "
                f"{format_time(next_arrival)} が、前の停車（順 {previous_sequence}）の"
                f"出発時刻 {format_time(previous_departure)} より前になります。"
            ),
            field="delta_seconds",
            stop_sequence=next_sequence,
            arrival=next_arrival,
            previous_sequence=previous_sequence,
            previous_departure=previous_departure,
            departure_time=format_time(next_departure_raw),
            delta_seconds=delta_seconds,
        )


__all__ = [
    "check_against_neighbors",
    "check_sequence_order",
    "check_shift_boundary",
    "check_span",
    "effective_arrival",
    "effective_departure",
]
