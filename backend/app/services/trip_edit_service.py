"""Trip の複製・時刻シフト・停車列の全置換（要件17 / 18 / 設計書 H-5）。

3 つの操作に共通する設計方針:

  1. **`version` を必須にする。** 表示していた内容が変わっていたら実行しない
  2. **時刻は秒の整数のまま計算する。** 24 時間超（`25:30`）が自然に保たれる。
     文字列や TIME 型を経由すると深夜便が壊れる（設計書 D-1 原則3）
  3. **時刻シフトは `dry_run` を既定にする。** 24 時間超をまたぐ結果は
     直感に反するため、確定前に見せる（要件18 / API 設計 6-3）
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.gtfs.gtfs_time import format_time
from app.gtfs.tables import TABLES
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.gtfs.core import Stop, StopTime, Trip
from app.models.gtfs.optional import Frequency
from app.models.user import User
from app.repositories import gtfs_repository
from app.services import (
    audit_service,
    dataset_service,
    gtfs_read_service,
    gtfs_write_service,
    id_generator,
    stop_time_order,
)

logger = get_logger(__name__)

# 1 Trip の停車数の上限（異常データの保険 / API 設計 6-3）
MAX_STOP_TIMES = 5_000
# dry_run の preview に載せる行数。全行返すと数千行の JSON になる
PREVIEW_LIMIT = 50


def _get_trip(
    session: Session, dataset: Dataset, trip_pk: int, *, for_update: bool = False
) -> Trip:
    statement = select(Trip).where(Trip.pk == trip_pk, Trip.dataset_id == dataset.id)
    if for_update:
        # 同じ便への変更を直列化する。読み取りだけの操作には付けない
        statement = statement.with_for_update().execution_options(populate_existing=True)
    trip = session.execute(statement).scalar_one_or_none()
    if trip is None:
        raise NotFoundError("Trip が見つかりません。", details={"trip_pk": trip_pk})
    return trip


def _check_version(trip: Trip, expected: int | None) -> None:
    """楽観ロック（API 設計 1-7）。

    `stop_times` は `version` 列を持たないため、**親 Trip の version で守る**
    （設計書 D-10）。停車列の操作もここを通す。
    """
    if expected is None:
        raise ValidationError("version を指定してください。", details={"field": "version"})
    if trip.version != expected:
        raise ConflictError(
            "この便は他の利用者によって更新されています。最新の内容を確認してください。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": trip.version,
                "trip_pk": trip.pk,
            },
        )


# =============================================================================
# Trip 複製（要件17）
# =============================================================================
def copy_trip(
    session: Session,
    dataset: Dataset,
    trip_pk: int,
    *,
    version: int | None,
    new_trip_id: str | None = None,
    service_pk: int | None = None,
    shape_pk: int | None = None,
    copy_frequencies: bool = True,
    time_shift_seconds: int = 0,
    actor: User | None = None,
) -> dict[str, Any]:
    """Trip を複製する（設計書 H-5）。

    `service_pk` / `shape_pk` を省略すると**元 Trip と共有**する。Shape は
    数百点を持つため、複製のたびに実体を増やすと同じ形状が量産される
    （要件17 が「共有」を求めている理由）。
    """
    dataset_service.ensure_editable(dataset)
    trip = _get_trip(session, dataset, trip_pk, for_update=True)
    _check_version(trip, version)

    info = TABLES["trips"]

    if new_trip_id is None:
        generated = id_generator.next_copy_id(session, info, dataset.id, trip.trip_id)
        trip_id = generated.value
        id_generation = {"rule": generated.rule, "attempts": generated.attempts}
    else:
        trip_id = new_trip_id
        id_generation = {"rule": "explicit", "attempts": 1}
        exists = session.scalar(
            select(func.count())
            .select_from(Trip)
            .where(Trip.dataset_id == dataset.id, Trip.trip_id == trip_id)
        )
        if exists:
            raise ConflictError(
                f"trip_id が重複しています: {trip_id}",
                code="DUPLICATE_GTFS_ID",
                details={"table": "trips", "column": "trip_id", "value": trip_id},
            )

    # 参照の差し替えは同じ Dataset 内に限る（要件5）
    for column, pk in (("services", service_pk), ("shapes", shape_pk)):
        if pk is None:
            continue
        target = TABLES[column]
        found = session.scalar(
            select(func.count())
            .select_from(target.model)
            .where(
                getattr(target.model, target.pk_attr) == pk,
                target.model.dataset_id == dataset.id,
            )
        )
        if not found:
            raise ValidationError(
                f"{column} の参照先が見つかりません。",
                details={"field": f"{column}_pk", "value": pk},
            )

    copied = Trip(
        dataset_id=dataset.id,
        trip_id=trip_id,
        route_pk=trip.route_pk,
        raw_route_id=trip.raw_route_id,
        service_pk=service_pk if service_pk is not None else trip.service_pk,
        raw_service_id=trip.raw_service_id if service_pk is None else None,
        shape_pk=shape_pk if shape_pk is not None else trip.shape_pk,
        raw_shape_id=trip.raw_shape_id if shape_pk is None else None,
        trip_headsign=trip.trip_headsign,
        trip_short_name=trip.trip_short_name,
        direction_id=trip.direction_id,
        block_id=trip.block_id,
        wheelchair_accessible=trip.wheelchair_accessible,
        bikes_allowed=trip.bikes_allowed,
        safe_duration_factor=trip.safe_duration_factor,
        safe_duration_offset=trip.safe_duration_offset,
        cars_allowed=trip.cars_allowed,
        jp_pattern_id=trip.jp_pattern_id,
        jp_pattern_pk=trip.jp_pattern_pk,
        jp_trip_desc=trip.jp_trip_desc,
        jp_trip_desc_symbol=trip.jp_trip_desc_symbol,
        jp_office_id=trip.jp_office_id,
        jp_office_pk=trip.jp_office_pk,
        extra_fields=dict(trip.extra_fields or {}),
        created_by=actor.id if actor else None,
        updated_by=actor.id if actor else None,
    )
    session.add(copied)
    session.flush()

    # 停車時刻は INSERT ... SELECT で 1 文で複製する（数百行でも 1 往復）
    columns = [
        "trip_pk",
        "stop_sequence",
        "stop_pk",
        "raw_stop_id",
        "arrival_time",
        "departure_time",
        "stop_headsign",
        "pickup_type",
        "drop_off_type",
        "continuous_pickup",
        "continuous_drop_off",
        "shape_dist_traveled",
        "timepoint",
        "extra_fields",
    ]
    shift = int(time_shift_seconds)

    if shift:
        # 複製と同時にシフトする場合、負値になる行が無いか先に確かめる
        violations = _negative_violations(session, trip_pk, shift)
        if violations:
            raise ValidationError(
                "シフト後の時刻が負になる行があります。",
                details={"violations": violations},
            )

    session.execute(
        text(
            f"""
            INSERT INTO stop_times ({", ".join(columns)})
            SELECT :new_trip_pk,
                   stop_sequence,
                   stop_pk,
                   raw_stop_id,
                   CASE WHEN arrival_time IS NULL THEN NULL
                        ELSE arrival_time + :shift END,
                   CASE WHEN departure_time IS NULL THEN NULL
                        ELSE departure_time + :shift END,
                   stop_headsign,
                   pickup_type,
                   drop_off_type,
                   continuous_pickup,
                   continuous_drop_off,
                   shape_dist_traveled,
                   timepoint,
                   extra_fields
              FROM stop_times
             WHERE trip_pk = :source_trip_pk
            """  # noqa: S608 - 列名は上のリテラル定義のみ
        ),
        {"new_trip_pk": copied.pk, "source_trip_pk": trip_pk, "shift": shift},
    )
    stop_time_count = (
        session.scalar(
            select(func.count()).select_from(StopTime).where(StopTime.trip_pk == copied.pk)
        )
        or 0
    )

    frequency_count = 0
    if copy_frequencies:
        rows = session.scalars(select(Frequency).where(Frequency.trip_pk == trip_pk)).all()
        for row in rows:
            session.add(
                Frequency(
                    dataset_id=dataset.id,
                    trip_pk=copied.pk,
                    raw_trip_id=row.raw_trip_id,
                    start_time=row.start_time + shift,
                    end_time=row.end_time + shift,
                    headway_secs=row.headway_secs,
                    exact_times=row.exact_times,
                    extra_fields=dict(row.extra_fields or {}),
                    created_by=actor.id if actor else None,
                    updated_by=actor.id if actor else None,
                )
            )
            frequency_count += 1

    session.flush()
    _bump_row_counts(
        session,
        dataset,
        {"trips": 1, "stop_times": stop_time_count, "frequencies": frequency_count},
    )

    audit_service.record(
        session,
        action="COPY_TRIP",
        actor=actor,
        dataset=dataset,
        entity_type="trips",
        entity_id=copied.pk,
        entity_gtfs_id=trip_id,
        summary=(
            f"便 {trip.trip_id} を {trip_id} として複製"
            f"（停車 {stop_time_count} 件"
            + (f" / 運行頻度 {frequency_count} 件" if frequency_count else "")
            + (f" / {shift // 60} 分シフト" if shift else "")
            + "）"
        ),
        after={
            "trip_id": trip_id,
            "source_trip_id": trip.trip_id,
            "stop_times": stop_time_count,
            "frequencies": frequency_count,
            "time_shift_seconds": shift,
        },
    )

    _, resolver = gtfs_read_service.resolve_table(dataset, "trips")
    serialized = gtfs_repository.serialize_rows(session, [copied], resolver, dataset_id=dataset.id)[
        0
    ]

    return {
        "trip": serialized,
        "copied": {"stop_times": stop_time_count, "frequencies": frequency_count},
        "id_generation": id_generation,
    }


# =============================================================================
# 時刻シフト（要件18）
# =============================================================================
def _shift_scope(trip_pk: int, after_stop_sequence: int | None) -> list[Any]:
    """シフトする停車の条件。`after_stop_sequence` があればそれより後ろだけ。"""
    conditions: list[Any] = [StopTime.trip_pk == trip_pk]
    if after_stop_sequence is not None:
        conditions.append(StopTime.stop_sequence > after_stop_sequence)
    return conditions


def _negative_violations(
    session: Session, trip_pk: int, delta: int, after_stop_sequence: int | None = None
) -> list[dict[str, Any]]:
    """シフト後に負になる行。**適用前に検査する**（設計書 H-5）。

    DB の `CHECK >= 0` に到達させない。到達させると「一部だけ更新されて
    失敗する」ことはないが、エラー内容から原因（どの停車か）が分からない。
    """
    if delta >= 0:
        return []

    rows = session.execute(
        select(StopTime.stop_sequence, StopTime.arrival_time, StopTime.departure_time)
        .where(
            *_shift_scope(trip_pk, after_stop_sequence),
            (
                (StopTime.arrival_time.isnot(None) & (StopTime.arrival_time + delta < 0))
                | (StopTime.departure_time.isnot(None) & (StopTime.departure_time + delta < 0))
            ),
        )
        .order_by(StopTime.stop_sequence)
        .limit(PREVIEW_LIMIT)
    ).all()

    return [
        {
            "stop_sequence": int(sequence),
            "arrival_time": format_time(arrival),
            "departure_time": format_time(departure),
            "result_seconds": min(
                value + delta for value in (arrival, departure) if value is not None
            ),
        }
        for sequence, arrival, departure in rows
    ]


def time_shift(
    session: Session,
    dataset: Dataset,
    trip_pk: int,
    *,
    version: int | None,
    delta_seconds: int,
    include_frequencies: bool = True,
    dry_run: bool = True,
    after_stop_sequence: int | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """停車時刻を一括でずらす（要件18）。

    **秒の整数のまま加算する。** `23:50 + 20分` は `24:10`（86400+600）に
    なり、GTFS の 24 時間超表記が自然に保たれる。NULL は NULL のまま。

    `after_stop_sequence` を渡すと、その停車より**後ろだけ**をずらす（停車 1 件の
    時刻を直したとき、以降の停車を同じ差で追従させる）。便の途中からずらす
    ので、便全体の開始を表す frequencies は動かさない。
    """
    if after_stop_sequence is not None:
        include_frequencies = False
    dataset_service.ensure_editable(dataset)
    trip = _get_trip(session, dataset, trip_pk, for_update=True)
    _check_version(trip, version)

    if delta_seconds == 0:
        raise ValidationError("シフト量が 0 です。", details={"field": "delta_seconds", "value": 0})

    violations = _negative_violations(session, trip_pk, delta_seconds, after_stop_sequence)
    if violations:
        raise ValidationError(
            "シフト後の時刻が負になる行があります。シフト量を見直してください。",
            details={"violations": violations, "delta_seconds": delta_seconds},
        )
    if after_stop_sequence is not None:
        # 途中から後ろだけをずらすと、境界の直前と直後で時刻が逆転しうる
        stop_time_order.check_shift_boundary(
            session,
            trip_pk=trip_pk,
            after_stop_sequence=after_stop_sequence,
            delta_seconds=delta_seconds,
        )

    rows = session.execute(
        select(
            StopTime.stop_sequence,
            StopTime.arrival_time,
            StopTime.departure_time,
            Stop.stop_name,
        )
        .outerjoin(Stop, Stop.pk == StopTime.stop_pk)
        .where(*_shift_scope(trip_pk, after_stop_sequence))
        .order_by(StopTime.stop_sequence)
    ).all()

    if not rows:
        if after_stop_sequence is not None:
            raise ValidationError(
                "指定した停車より後ろに停車がありません。",
                details={"trip_pk": trip_pk, "after_stop_sequence": after_stop_sequence},
            )
        raise ValidationError("この便には停車時刻がありません。", details={"trip_pk": trip_pk})

    preview: list[dict[str, Any]] = []
    crosses_midnight = False
    for sequence, arrival, departure, stop_name in rows[:PREVIEW_LIMIT]:
        after_arrival = None if arrival is None else arrival + delta_seconds
        after_departure = None if departure is None else departure + delta_seconds
        for before_value, after_value in ((arrival, after_arrival), (departure, after_departure)):
            # 24 時間の境界をまたいだか（結果が直感に反する場面）
            if (
                before_value is not None
                and after_value is not None
                and (before_value < 86_400) != (after_value < 86_400)
            ):
                crosses_midnight = True
        preview.append(
            {
                "stop_sequence": int(sequence),
                "stop_name": stop_name,
                "arrival_time": {
                    "before": format_time(arrival),
                    "after": format_time(after_arrival),
                },
                "departure_time": {
                    "before": format_time(departure),
                    "after": format_time(after_departure),
                },
            }
        )

    frequency_rows = (
        session.scalar(
            select(func.count()).select_from(Frequency).where(Frequency.trip_pk == trip_pk)
        )
        or 0
    )
    affected_frequencies = int(frequency_rows) if include_frequencies else 0

    warnings: list[dict[str, str]] = []
    if crosses_midnight:
        warnings.append(
            {
                "code": "CROSSES_MIDNIGHT",
                "message": "24:00 を超える時刻が発生します（GTFS では正当な表記です）。",
            }
        )

    result: dict[str, Any] = {
        "dry_run": dry_run,
        "delta_seconds": delta_seconds,
        "affected": {"stop_times": len(rows), "frequencies": affected_frequencies},
        "preview": preview,
        "preview_truncated": len(rows) > PREVIEW_LIMIT,
        "warnings": warnings,
    }

    if dry_run:
        return result

    session.execute(
        update(StopTime)
        .where(*_shift_scope(trip_pk, after_stop_sequence))
        .values(
            arrival_time=StopTime.arrival_time + delta_seconds,
            departure_time=StopTime.departure_time + delta_seconds,
        )
    )
    if include_frequencies and affected_frequencies:
        session.execute(
            update(Frequency)
            .where(Frequency.trip_pk == trip_pk)
            .values(
                start_time=Frequency.start_time + delta_seconds,
                end_time=Frequency.end_time + delta_seconds,
            )
        )

    # 親 Trip の version を進める。停車列が変わったことを他の利用者へ伝える
    trip.version += 1
    if actor is not None:
        trip.updated_by = actor.id
    session.flush()

    audit_service.record(
        session,
        action="TIME_SHIFT",
        actor=actor,
        dataset=dataset,
        entity_type="trips",
        entity_id=trip_pk,
        entity_gtfs_id=trip.trip_id,
        summary=(
            f"便 {trip.trip_id} の時刻を {delta_seconds // 60:+d} 分シフト（停車 {len(rows)} 件"
            + (f"、順 {after_stop_sequence} より後ろ" if after_stop_sequence is not None else "")
            + "）"
        ),
        after={
            "delta_seconds": delta_seconds,
            "after_stop_sequence": after_stop_sequence,
            "stop_times": len(rows),
            "frequencies": affected_frequencies,
        },
    )

    result["applied"] = True
    result["trip_version"] = trip.version
    return result


# =============================================================================
# 停車 1 件の時刻編集＋後続シフト（単一 API・単一トランザクション）
# =============================================================================
def update_stop_time(
    session: Session,
    dataset: Dataset,
    trip_pk: int,
    stop_time_pk: int,
    *,
    version: int | None,
    arrival_time: str | None,
    departure_time: str | None,
    shift_following: bool = False,
    actor: User | None = None,
) -> dict[str, Any]:
    """対象停車の時刻を直し、必要なら後続停車も同じ差だけずらす。

    画面は以前「停止時刻を PATCH → 後続を time-shift」の 2 回に分けていた。
    その間でどちらかが失敗すると半分だけ書き換わった状態が残り、2 回目の
    version も噛み合わない。ここでは親 Trip をロックして version を 1 回だけ
    進め、対象の更新・後続のシフト・監査ログを同じトランザクションに収める。

    **元の到着・出発のどちらかが未設定の停車では後続シフトを拒否する。**
    欠損を 0 秒として差を計算すると、空欄に 08:00 を入れただけで後続が
    8 時間ずれる。停車単体の時刻補完（`shift_following=False`）は許可する。
    """
    from app.gtfs.field_input import resolve_input

    dataset_service.ensure_editable(dataset)
    trip = _get_trip(session, dataset, trip_pk, for_update=True)
    _check_version(trip, version)

    info, resolver = gtfs_read_service.resolve_table(dataset, "stop_times")
    row = session.execute(
        select(StopTime).where(StopTime.pk == stop_time_pk, StopTime.trip_pk == trip_pk)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(
            "停車時刻が見つかりません。",
            details={"trip_pk": trip_pk, "stop_time_pk": stop_time_pk},
        )

    original_arrival = row.arrival_time
    original_departure = row.departure_time

    values = resolve_input(
        info,
        resolver.file_spec,
        {"arrival_time": arrival_time, "departure_time": departure_time},
        partial=True,
    )
    new_arrival = values.get("arrival_time", original_arrival)
    new_departure = values.get("departure_time", original_departure)

    if new_arrival is not None and new_departure is not None and new_departure < new_arrival:
        raise ValidationError(
            "出発時刻は到着時刻以降にしてください。",
            details={
                "field": "departure_time",
                "arrival_time": format_time(new_arrival),
                "departure_time": format_time(new_departure),
            },
        )

    delta_seconds = 0
    if shift_following:
        if original_arrival is None or original_departure is None:
            raise ValidationError(
                "元の到着・出発時刻が未設定の停車は、後続の停車を自動で追従できません。",
                details={
                    "field": "shift_following",
                    "reason": "MISSING_ORIGINAL_TIME",
                    "stop_sequence": int(row.stop_sequence),
                    "arrival_time": format_time(original_arrival),
                    "departure_time": format_time(original_departure),
                },
            )
        if new_arrival is None or new_departure is None:
            raise ValidationError(
                "後続の停車を追従するには、到着・出発の両方の時刻を設定してください。",
                details={
                    "field": "shift_following",
                    "reason": "MISSING_NEW_TIME",
                    "stop_sequence": int(row.stop_sequence),
                },
            )
        departure_delta = new_departure - original_departure
        delta_seconds = departure_delta if departure_delta != 0 else new_arrival - original_arrival

    if delta_seconds != 0:
        violations = _negative_violations(session, trip_pk, delta_seconds, int(row.stop_sequence))
        if violations:
            raise ValidationError(
                "後続の停車が 0 時より前になるため保存できません。時刻の変更を取り消してください。",
                details={
                    "violations": violations,
                    "delta_seconds": delta_seconds,
                    "stop_sequence": int(row.stop_sequence),
                },
            )

    # 前後の停車と時刻が逆転しないことを、後続シフト後の値で確認する
    stop_time_order.check_against_neighbors(
        session,
        trip_pk=trip_pk,
        sequence=int(row.stop_sequence),
        arrival=new_arrival,
        departure=new_departure,
        next_shift_seconds=delta_seconds if shift_following else 0,
    )

    before = {
        "stop_sequence": int(row.stop_sequence),
        "arrival_time": format_time(original_arrival),
        "departure_time": format_time(original_departure),
    }

    row.arrival_time = new_arrival
    row.departure_time = new_departure

    shifted = 0
    if shift_following and delta_seconds != 0:
        result = session.execute(
            update(StopTime)
            .where(*_shift_scope(trip_pk, int(row.stop_sequence)))
            .values(
                arrival_time=StopTime.arrival_time + delta_seconds,
                departure_time=StopTime.departure_time + delta_seconds,
            )
        )
        shifted = int(getattr(result, "rowcount", 0) or 0)

    # 親の version は **1 回だけ** 進める（対象更新と後続シフトをまとめて 1 変更）
    trip.version += 1
    if actor is not None:
        trip.updated_by = actor.id
    session.flush()

    serialized = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)[0]

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stop_times",
        entity_id=stop_time_pk,
        entity_gtfs_id=trip.trip_id,
        summary=(
            f"便 {trip.trip_id} の順 {row.stop_sequence} の時刻を更新"
            + (
                f"（後続 {shifted} 件を {delta_seconds:+d} 秒シフト）"
                if shift_following and delta_seconds != 0
                else ""
            )
        ),
        before=before,
        after={
            "stop_sequence": int(row.stop_sequence),
            "arrival_time": format_time(new_arrival),
            "departure_time": format_time(new_departure),
            "shift_following": shift_following,
            "delta_seconds": delta_seconds,
            "shifted_stop_times": shifted,
            "trip_version": trip.version,
        },
    )

    return {
        "stop_time": serialized,
        "trip_version": trip.version,
        "shifted_stop_times": shifted,
        "delta_seconds": delta_seconds,
    }


# =============================================================================
# 停留所を選んで便を作る
# =============================================================================
def create_trip_from_stops(
    session: Session,
    dataset: Dataset,
    *,
    trip_id: str,
    route_pk: int,
    service_pk: int,
    stop_pks: list[int],
    trip_headsign: str | None = None,
    direction_id: int | None = None,
    shape_pk: int | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """選んだ停留所の順に停車を持つ便を 1 トランザクションで作る。

    **時刻は入れない。** 停留所を選んだだけでは時刻は決まらないため、
    到着・出発は空欄のまま stop_sequence だけを採番する。時刻は作成後に
    便編集画面で入力する。

    **途中で失敗したら便も残さない。** 便の作成と停車の登録を分けて呼ぶと、
    停車の検証で失敗したときに停留所の無い便だけが残る。同じ Session の
    トランザクションにまとめ、例外時は呼び出し側のロールバックに任せる。
    """
    dataset_service.ensure_editable(dataset)
    if len(stop_pks) < 2:
        raise ValidationError(
            "停留所を 2 つ以上選んでください。",
            details={"field": "stop_pks", "min": 2},
        )
    if len(stop_pks) > MAX_STOP_TIMES:
        raise ValidationError(
            f"停留所が多すぎます（上限 {MAX_STOP_TIMES:,} か所）。",
            details={"field": "stop_pks", "count": len(stop_pks), "limit": MAX_STOP_TIMES},
        )
    for index in range(1, len(stop_pks)):
        if stop_pks[index] == stop_pks[index - 1]:
            raise ValidationError(
                "同じ停留所を続けて登録することはできません。",
                details={
                    "field": "stop_pks",
                    "index": index + 1,
                    "stop_pk": stop_pks[index],
                },
            )

    # 参照先がこの Dataset の停留所か（要件 5）。同じ停留所を 2 回選ぶ
    # 折り返し便は許すため、重複は消さずに有無だけを見る。
    unique_pks = list(dict.fromkeys(stop_pks))
    found = set(
        session.scalars(
            select(Stop.pk).where(Stop.dataset_id == dataset.id, Stop.pk.in_(unique_pks))
        ).all()
    )
    missing = [pk for pk in unique_pks if pk not in found]
    if missing:
        raise ValidationError(
            "停留所の参照先が見つかりません（この Dataset にありません）。",
            details={"field": "stop_pks", "values": missing},
        )

    payload: dict[str, Any] = {
        "trip_id": trip_id,
        "route_id_pk": route_pk,
        "service_id_pk": service_pk,
    }
    if trip_headsign is not None:
        payload["trip_headsign"] = trip_headsign
    if direction_id is not None:
        payload["direction_id"] = direction_id
    if shape_pk is not None:
        payload["shape_id_pk"] = shape_pk

    created = gtfs_write_service.create_row(session, dataset, "trips", payload, actor=actor)
    trip_pk = int(created["pk"])
    version = created.get("version")
    if not isinstance(version, int):
        version = _get_trip(session, dataset, trip_pk).version

    replace_stop_times(
        session,
        dataset,
        trip_pk,
        version=version,
        stop_times=[{"stop_pk": pk} for pk in stop_pks],
        actor=actor,
    )

    trip = _get_trip(session, dataset, trip_pk)
    _, resolver = gtfs_read_service.resolve_table(dataset, "trips")
    serialized = gtfs_repository.serialize_rows(session, [trip], resolver, dataset_id=dataset.id)[0]
    return {"trip": serialized, "stop_times": len(stop_pks)}


# =============================================================================
# 停車列の全置換（API 設計 6-4）
# =============================================================================
def replace_stop_times(
    session: Session,
    dataset: Dataset,
    trip_pk: int,
    *,
    version: int | None,
    stop_times: list[dict[str, Any]],
    actor: User | None = None,
) -> dict[str, Any]:
    """停車列をまとめて置き換える。

    **`stop_sequence` は配列の順序から 1 起点で自動採番する**（API 設計 6-4）。
    利用者に連番を手で管理させない。個別行の `stop_sequence` を動かす API を
    作らないのも同じ理由で、`UNIQUE(trip_pk, stop_sequence)` と衝突する
    中間状態を作らざるを得なくなる。
    """
    dataset_service.ensure_editable(dataset)
    trip = _get_trip(session, dataset, trip_pk, for_update=True)
    _check_version(trip, version)

    if not stop_times:
        raise ValidationError(
            "停車時刻が空です。便から全停車を消す場合は便自体を削除してください。",
            details={"field": "stop_times"},
        )
    if len(stop_times) > MAX_STOP_TIMES:
        raise ValidationError(
            f"停車数が多すぎます（上限 {MAX_STOP_TIMES:,}）。",
            details={"count": len(stop_times), "limit": MAX_STOP_TIMES},
        )

    from app.gtfs.field_input import resolve_input

    info = TABLES["stop_times"]
    _, resolver = gtfs_read_service.resolve_table(dataset, "stop_times")

    # 参照先の停留所がこの Dataset にあるか（要件5）
    stop_pks: set[int] = set()
    for index, item in enumerate(stop_times, start=1):
        if item.get("stop_pk") is None:
            raise ValidationError(
                "各行に stop_pk を指定してください。",
                details={"field": "stop_pk", "row": index},
            )
        try:
            stop_pks.add(int(item["stop_pk"]))
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "stop_pk は整数で指定してください。",
                details={"field": "stop_pk", "row": index, "value": item.get("stop_pk")},
            ) from exc
    found = set(
        session.scalars(
            select(Stop.pk).where(Stop.dataset_id == dataset.id, Stop.pk.in_(stop_pks))
        ).all()
    )
    missing = stop_pks - found
    if missing:
        raise ValidationError(
            "停留所の参照先が見つかりません（この Dataset 内にありません）。",
            details={"field": "stop_pk", "values": sorted(missing)},
        )

    # SQLAlchemy の executemany は全行で同じバインドキーを要求する。
    # resolve_input(partial=True) は指定された列だけ返すため、全列を揃える。
    _stop_time_columns = (
        "trip_pk",
        "stop_sequence",
        "stop_pk",
        "raw_stop_id",
        "arrival_time",
        "departure_time",
        "stop_headsign",
        "pickup_type",
        "drop_off_type",
        "continuous_pickup",
        "continuous_drop_off",
        "shape_dist_traveled",
        "timepoint",
        "extra_fields",
    )
    prepared: list[dict[str, Any]] = []
    for index, item in enumerate(stop_times, start=1):
        # API は `stop_pk`（API 設計 6-4 の例）で受けるが、汎用の入力解決は
        # spec の列名 + `_pk`（`stop_id_pk`）で受ける。ここで橋渡しする。
        # 利用者向けの名前を設計どおりに保ちつつ、検証は共通実装に通すため。
        payload = {
            ("stop_id_pk" if key == "stop_pk" else key): value
            for key, value in item.items()
            if key != "stop_sequence"
        }
        values = resolve_input(info, resolver.file_spec, payload, partial=True)
        values["trip_pk"] = trip_pk
        values["stop_sequence"] = index
        values.setdefault("extra_fields", {})
        if values.get("stop_pk") is None:
            raise ValidationError(
                "各行に stop_pk を指定してください。",
                details={"field": "stop_pk", "row": index},
            )
        stop_time_order.check_span(
            arrival=values.get("arrival_time"),
            departure=values.get("departure_time"),
            field="departure_time",
            row=index,
        )
        normalized = {column: values.get(column) for column in _stop_time_columns}
        normalized["extra_fields"] = values.get("extra_fields") or {}
        prepared.append(normalized)

    stop_time_order.check_sequence_order(
        (int(item["stop_sequence"]), item["arrival_time"], item["departure_time"])
        for item in prepared
    )

    before_count = (
        session.scalar(
            select(func.count()).select_from(StopTime).where(StopTime.trip_pk == trip_pk)
        )
        or 0
    )

    # 全置換。既存行の pk は保てないため、Audit に件数を残す
    session.execute(delete(StopTime).where(StopTime.trip_pk == trip_pk))
    session.execute(insert(StopTime), prepared)

    trip.version += 1
    if actor is not None:
        trip.updated_by = actor.id
    session.flush()

    _bump_row_counts(session, dataset, {"stop_times": len(prepared) - int(before_count)})

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stop_times",
        entity_id=trip_pk,
        entity_gtfs_id=trip.trip_id,
        summary=f"便 {trip.trip_id} の停車列を置換（{before_count} 件 → {len(prepared)} 件）",
        before={"stop_times": int(before_count)},
        after={"stop_times": len(prepared)},
    )

    return {
        "trip_pk": trip_pk,
        "trip_version": trip.version,
        "stop_times": len(prepared),
        "replaced": int(before_count),
    }


def _bump_row_counts(session: Session, dataset: Dataset, deltas: dict[str, int]) -> None:
    """行数キャッシュの差分更新（設計書 E-3）。"""
    counts = dict(dataset.row_counts or {})
    changed = False
    for table, delta in deltas.items():
        if delta == 0:
            continue
        counts[table] = max(0, int(counts.get(table, 0)) + delta)
        changed = True
    if changed:
        dataset.row_counts = counts
        session.flush()


__all__ = [
    "MAX_STOP_TIMES",
    "PREVIEW_LIMIT",
    "copy_trip",
    "create_trip_from_stops",
    "replace_stop_times",
    "time_shift",
    "update_stop_time",
]
