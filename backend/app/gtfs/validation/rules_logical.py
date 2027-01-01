"""論理整合性の検査（要件12）。

DB へ積んだ後に SQL で集合演算として検査する。Python で全行を回すより速く、
数百万行の `stop_times` でも実用的な時間で終わる。

**FK だけに頼らず独自 Validation を実装する**（要件51-5）。FK は「参照先が
存在するか」しか見ないが、GTFS には「便に停車時刻が 1 件も無い」「時刻が逆行
している」のような、FK では表せない不整合がある。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import text

from app.gtfs.gtfs_time import format_time
from app.gtfs.validation.codes import Code
from app.gtfs.validation.context import ValidationContext

# 1 ルールで報告する最大件数。全件は IssueCollector 側でも打ち切られるが、
# SQL の結果セット自体を小さく保つ。
_ROW_LIMIT = 5_000


def _query(ctx: ValidationContext, sql: str, **params: Any) -> Iterator[Any]:
    result = ctx.session.execute(text(sql), {"ds": ctx.dataset_id, **params})
    yield from result.all()


def check_services_without_definition(ctx: ValidationContext) -> None:
    """calendar にも calendar_dates にも定義が無い service（要件12）。

    `services` を ID の受け皿として設けた（設計書 D-7）ことで、この検査が
    1 本のクエリで書ける。
    """
    rows = _query(
        ctx,
        """
        SELECT s.pk, s.service_id
          FROM services AS s
          LEFT JOIN calendar AS c ON c.service_pk = s.pk
         WHERE s.dataset_id = :ds
           AND c.service_pk IS NULL
           AND NOT EXISTS (
                 SELECT 1 FROM calendar_dates AS d WHERE d.service_pk = s.pk
               )
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, service_id in rows:
        ctx.collector.error(
            Code.SERVICE_WITHOUT_CALENDAR,
            f"service_id={service_id} は calendar.txt にも calendar_dates.txt にも"
            "定義がありません。",
            entity_table="services",
            entity_pk=int(pk),
            entity_gtfs_id=str(service_id),
        )


def check_trips_without_stop_times(ctx: ValidationContext) -> None:
    rows = _query(
        ctx,
        """
        SELECT t.pk, t.trip_id, count(st.pk) AS stop_count
          FROM trips AS t
          LEFT JOIN stop_times AS st ON st.trip_pk = t.pk
         WHERE t.dataset_id = :ds
         GROUP BY t.pk, t.trip_id
        HAVING count(st.pk) < 2
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id, stop_count in rows:
        if stop_count == 0:
            ctx.collector.error(
                Code.TRIP_WITHOUT_STOP_TIMES,
                f"trip_id={trip_id} に停車時刻が 1 件もありません。",
                entity_table="trips",
                entity_pk=int(pk),
                entity_gtfs_id=str(trip_id),
            )
        else:
            ctx.collector.error(
                Code.TRIP_WITH_SINGLE_STOP_TIME,
                f"trip_id={trip_id} の停車時刻が 1 件だけです。便には 2 件以上必要です。",
                entity_table="trips",
                entity_pk=int(pk),
                entity_gtfs_id=str(trip_id),
            )


def check_stop_time_ordering(ctx: ValidationContext) -> None:
    """停車順に対して時刻が逆行していないか。

    24 時間超の時刻を秒で保持しているため、単純な比較で判定できる。
    TIME 型だと `23:50 → 00:10` が逆行に見えてしまう。
    """
    rows = _query(
        ctx,
        """
        WITH ordered AS (
            SELECT st.pk,
                   st.trip_pk,
                   t.trip_id,
                   st.stop_sequence,
                   coalesce(st.arrival_time, st.departure_time) AS arrive,
                   coalesce(st.departure_time, st.arrival_time) AS depart,
                   lag(coalesce(st.departure_time, st.arrival_time))
                       OVER (PARTITION BY st.trip_pk ORDER BY st.stop_sequence)
                       AS previous_depart
              FROM stop_times AS st
              JOIN trips AS t ON t.pk = st.trip_pk
             WHERE t.dataset_id = :ds
        )
        SELECT pk, trip_id, stop_sequence, arrive, previous_depart
          FROM ordered
         WHERE arrive IS NOT NULL
           AND previous_depart IS NOT NULL
           AND arrive < previous_depart
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id, sequence, arrive, previous in rows:
        ctx.collector.error(
            Code.STOP_TIME_DECREASING,
            f"trip_id={trip_id} 順序{sequence}: 到着 {format_time(arrive)} が"
            f"前の停留所の出発 {format_time(previous)} より前です。",
            entity_table="stop_times",
            entity_pk=int(pk),
            entity_gtfs_id=str(trip_id),
        )


def check_first_last_times(ctx: ValidationContext) -> None:
    """端点・確定時刻・乗降時間帯の条件に従って発着時刻を検証する。"""
    rows = _query(
        ctx,
        """
        WITH bounds AS (
            SELECT st.pk, t.trip_id, st.stop_sequence, st.arrival_time, st.departure_time,
                   st.timepoint,
                   (NULLIF(BTRIM(st.extra_fields ->> 'start_pickup_drop_off_window'), '')
                       IS NOT NULL OR
                    NULLIF(BTRIM(st.extra_fields ->> 'end_pickup_drop_off_window'), '')
                       IS NOT NULL) AS has_window,
                   row_number() OVER (PARTITION BY st.trip_pk ORDER BY st.stop_sequence) AS first_n,
                   row_number() OVER (
                       PARTITION BY st.trip_pk ORDER BY st.stop_sequence DESC
                   ) AS last_n
              FROM stop_times AS st
              JOIN trips AS t ON t.pk = st.trip_pk
             WHERE t.dataset_id = :ds
        )
        SELECT pk, trip_id, stop_sequence, has_window, timepoint = 1
          FROM bounds
         WHERE (has_window AND (arrival_time IS NOT NULL OR departure_time IS NOT NULL))
            OR (NOT has_window AND (
                 ((first_n = 1 OR last_n = 1 OR timepoint = 1) AND arrival_time IS NULL)
                 OR (timepoint = 1 AND departure_time IS NULL)))
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id, sequence, has_window, exact in rows:
        if has_window:
            code = Code.FLEX_WINDOW_WITH_STOP_TIME
            message = "乗降時間帯と到着・出発時刻は併記できません。"
        elif exact:
            code = Code.MISSING_TIMEPOINT_TIME
            message = "確定時刻の行には到着・出発時刻が必須です。"
        else:
            code = Code.MISSING_FIRST_LAST_TIME
            message = "最初と最後の停車地点には到着時刻が必須です。"
        ctx.collector.error(
            code,
            f"trip_id={trip_id} 順序{sequence}: {message}",
            entity_table="stop_times",
            entity_pk=int(pk),
            entity_gtfs_id=str(trip_id),
        )


def check_stops_without_coordinates(ctx: ValidationContext) -> None:
    """座標が無い停留所。

    地図に出せないため、UI では件数を別に示す（UI 設計 7章）。
    「地図に無いから存在しない」という誤解を防ぐ。
    """
    rows = _query(
        ctx,
        """
        SELECT pk, stop_id, stop_name
          FROM stops
         WHERE dataset_id = :ds
           AND (stop_lat IS NULL OR stop_lon IS NULL)
           AND location_type IN (0, 1, 2)
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, stop_id, stop_name in rows:
        ctx.collector.error(
            Code.STOP_WITHOUT_COORDINATES,
            f"stop_id={stop_id}（{stop_name or '名称なし'}）に座標がありません。",
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=str(stop_id),
        )


def check_unresolved_references(ctx: ValidationContext) -> None:
    """`raw_*_id` が残っている行（未解決参照）。

    Import 時にも指摘しているが、再検証（Import 後の編集で壊れた場合）でも
    検出できるようにする。同じ code なので UI 上は同じグループに並ぶ。
    """
    targets = (
        ("trips", "raw_route_id", "route_id", Code.UNRESOLVED_ROUTE_ID, "trip_id"),
        ("trips", "raw_service_id", "service_id", Code.UNRESOLVED_SERVICE_ID, "trip_id"),
        ("trips", "raw_shape_id", "shape_id", Code.UNRESOLVED_SHAPE_ID, "trip_id"),
        ("routes", "raw_agency_id", "agency_id", Code.UNRESOLVED_AGENCY_ID, "route_id"),
        (
            "stops",
            "raw_parent_station",
            "parent_station",
            Code.UNRESOLVED_PARENT_STATION,
            "stop_id",
        ),
        ("stops", "raw_level_id", "level_id", Code.UNRESOLVED_LEVEL_ID, "stop_id"),
    )

    for table, raw_column, csv_column, code, id_column in targets:
        rows = _query(
            ctx,
            f"""
            SELECT pk, {id_column}, {raw_column}
              FROM {table}
             WHERE dataset_id = :ds AND {raw_column} IS NOT NULL
             LIMIT :limit
            """,  # noqa: S608 - 識別子はすべてこのモジュール内の定数
            limit=_ROW_LIMIT,
        )
        for pk, gtfs_id, raw_value in rows:
            ctx.collector.error(
                code,
                f"{table}: {csv_column} = {raw_value!r} が存在しません（{id_column}={gtfs_id}）。",
                entity_table=table,
                entity_pk=int(pk),
                entity_gtfs_id=str(gtfs_id),
                column_name=csv_column,
            )

    # stop_times は行数が多いので件数を絞って報告する
    rows = _query(
        ctx,
        """
        SELECT st.pk, t.trip_id, st.raw_stop_id
          FROM stop_times AS st
          JOIN trips AS t ON t.pk = st.trip_pk
         WHERE t.dataset_id = :ds AND st.raw_stop_id IS NOT NULL
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id, raw_stop in rows:
        ctx.collector.error(
            Code.UNRESOLVED_STOP_ID,
            f"stop_times: stop_id = {raw_stop!r} が存在しません（trip_id={trip_id}）。",
            entity_table="stop_times",
            entity_pk=int(pk),
            entity_gtfs_id=str(trip_id),
            column_name="stop_id",
        )


def check_translation_targets(ctx: ValidationContext) -> None:
    """translations の参照先が実在するか。

    `table_name` + `record_id` はポリモーフィックな参照なので FK を張っていない
    （設計書 D-12）。その代わりここで検査する。
    """
    # 参照先テーブルと ID 列の対応。GTFS の table_name は拡張子なしの単数形。
    mapping = {
        "agency": ("agency", "agency_id"),
        "stops": ("stops", "stop_id"),
        "routes": ("routes", "route_id"),
        "trips": ("trips", "trip_id"),
        "levels": ("levels", "level_id"),
        "pathways": ("pathways", "pathway_id"),
        "attributions": ("attributions", "attribution_id"),
    }

    for table_name, (table, id_column) in mapping.items():
        rows = _query(
            ctx,
            f"""
            SELECT tr.pk, tr.record_id, tr.field_name, tr.language
              FROM translations AS tr
             WHERE tr.dataset_id = :ds
               AND tr.table_name = :table_name
               AND tr.record_id IS NOT NULL
               AND NOT EXISTS (
                     SELECT 1 FROM {table} AS target
                      WHERE target.dataset_id = :ds AND target.{id_column} = tr.record_id
                   )
             LIMIT :limit
            """,  # noqa: S608 - 識別子は上の定数表由来
            table_name=table_name,
            limit=_ROW_LIMIT,
        )
        for pk, record_id, field_name, language in rows:
            ctx.collector.warning(
                Code.UNRESOLVED_TRANSLATION_TARGET,
                f"translations.txt: {table_name}.{field_name}（{language}）の "
                f"record_id = {record_id!r} が存在しません。",
                entity_table="translations",
                entity_pk=int(pk),
                column_name="record_id",
            )


def check_feed_info_for_translations(ctx: ValidationContext) -> None:
    if "translations.txt" in ctx.present_files and "feed_info.txt" not in ctx.present_files:
        ctx.collector.error(
            Code.FEED_INFO_REQUIRED_FOR_TRANSLATIONS,
            "translations.txt がある場合は feed_info.txt が必須です。",
            filename="feed_info.txt",
        )


def check_transfer_required_fields(ctx: ValidationContext) -> None:
    rows = _query(
        ctx,
        """
        SELECT pk, COALESCE(transfer_type, 0),
               (from_stop_pk IS NULL AND raw_from_stop_id IS NULL),
               (to_stop_pk IS NULL AND raw_to_stop_id IS NULL),
               (from_trip_pk IS NULL AND raw_from_trip_id IS NULL),
               (to_trip_pk IS NULL AND raw_to_trip_id IS NULL),
               min_transfer_time IS NULL
          FROM transfers
         WHERE dataset_id = :ds
           AND ((COALESCE(transfer_type, 0) BETWEEN 0 AND 3
                 AND ((from_stop_pk IS NULL AND raw_from_stop_id IS NULL)
                      OR (to_stop_pk IS NULL AND raw_to_stop_id IS NULL)))
                OR (transfer_type IN (4, 5)
                    AND ((from_trip_pk IS NULL AND raw_from_trip_id IS NULL)
                         OR (to_trip_pk IS NULL AND raw_to_trip_id IS NULL)))
                OR (transfer_type = 2 AND min_transfer_time IS NULL))
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, kind, from_stop, to_stop, from_trip, to_trip, min_time in rows:
        required = (
            (("from_stop_id", from_stop), ("to_stop_id", to_stop))
            if kind <= 3
            else (("from_trip_id", from_trip), ("to_trip_id", to_trip))
        )
        for field, missing in (*required, ("min_transfer_time", kind == 2 and min_time)):
            if missing:
                ctx.collector.error(
                    Code.TRANSFER_REQUIRED_FIELD,
                    f"transfer_type={kind} の場合は {field} が必須です。",
                    entity_table="transfers",
                    entity_pk=int(pk),
                    column_name=field,
                )


def check_trip_shape_for_continuous(ctx: ValidationContext) -> None:
    rows = _query(
        ctx,
        """
        SELECT t.pk, t.trip_id
          FROM trips AS t
          JOIN routes AS r ON r.pk = t.route_pk
         WHERE t.dataset_id = :ds
           AND t.shape_pk IS NULL AND t.raw_shape_id IS NULL
           AND EXISTS (
               SELECT 1 FROM stop_times AS st
                WHERE st.trip_pk = t.pk
                  AND (COALESCE(st.continuous_pickup, r.continuous_pickup) IN (0, 2, 3)
                       OR COALESCE(st.continuous_drop_off, r.continuous_drop_off) IN (0, 2, 3))
           )
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id in rows:
        ctx.collector.error(
            Code.TRIP_SHAPE_REQUIRED_FOR_CONTINUOUS,
            f"フリー乗降を設定した便 {trip_id} には shape_id が必須です。",
            entity_table="trips",
            entity_pk=int(pk),
            entity_gtfs_id=str(trip_id),
            column_name="shape_id",
        )


def check_license_source(ctx: ValidationContext) -> None:
    rows = _query(
        ctx,
        """
        SELECT pk FROM licenses
         WHERE dataset_id = :ds
           AND ((NULLIF(BTRIM(license_spdx_id), '') IS NULL)
                = (NULLIF(BTRIM(custom_license_url), '') IS NULL))
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for (pk,) in rows:
        ctx.collector.error(
            Code.LICENSE_SOURCE_REQUIRED,
            "SPDX ID と独自ライセンスの URL のいずれか一つを指定してください。",
            entity_table="licenses",
            entity_pk=int(pk),
        )


def check_stop_access(ctx: ValidationContext) -> None:
    rows = _query(
        ctx,
        """
        SELECT s.pk, s.stop_id,
               COALESCE(s.location_type, 0) <> 0
               OR (s.parent_station_pk IS NULL AND s.raw_parent_station IS NULL) AS invalid_stop
          FROM stops AS s
         WHERE s.dataset_id = :ds AND s.stop_access IS NOT NULL
           AND (COALESCE(s.location_type, 0) <> 0
                OR (s.parent_station_pk IS NULL AND s.raw_parent_station IS NULL)
                OR (s.stop_access = 1 AND EXISTS (
                    SELECT 1 FROM pathways AS p
                     WHERE p.from_stop_pk = s.pk OR p.to_stop_pk = s.pk
                )))
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, stop_id, invalid_stop in rows:
        message = (
            "stop_access は親駅のある停留所・乗り場にだけ指定できます。"
            if invalid_stop
            else "道路から直接アクセスする停留所を駅構内通路に指定できません。"
        )
        ctx.collector.error(
            Code.STOP_ACCESS_FORBIDDEN,
            message,
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=stop_id,
            column_name="stop_access",
        )


RULES = (
    check_license_source,
    check_stop_access,
    check_feed_info_for_translations,
    check_transfer_required_fields,
    check_trip_shape_for_continuous,
    check_services_without_definition,
    check_trips_without_stop_times,
    check_stop_time_ordering,
    check_first_last_times,
    check_stops_without_coordinates,
    check_unresolved_references,
    check_translation_targets,
)
