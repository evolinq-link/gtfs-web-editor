"""GTFS-JP 固有のルール（設計書 A-5-5 の追加ルール 10 件）。

国際標準基準の検証では見逃す項目であり、**GTFS-JP 対応の核心**である。
`international` プロファイルでは適用しない。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.gtfs.spec import Requirement
from app.gtfs.validation.codes import Code
from app.gtfs.validation.context import ValidationContext

_ROW_LIMIT = 5_000

JP_PROFILES = frozenset({"gtfs_jp_4", "gtfs_jp_3"})

# 読み仮名の言語コード（GTFS-JP 第4.0版 11章）
READING_LANGUAGE = "ja-Hrkt"
ENGLISH_LANGUAGE = "en"

# translations.table_name に使う値（拡張子なし）
_TABLE_NAME_BY_TABLE = {
    "stops": "stops",
    "agency": "agency",
    "routes": "routes",
    "trips": "trips",
    "stop_times": "stop_times",
    "attributions": "attributions",
    "feed_info": "feed_info",
}


def _rows(ctx: ValidationContext, sql: str, **params: Any) -> list[Any]:
    return list(ctx.session.execute(text(sql), {"ds": ctx.dataset_id, **params}).all())


# =============================================================================
def check_stop_name_readings(ctx: ValidationContext) -> None:
    """**停留所名の読み仮名（ja-Hrkt）は GTFS-JP で必須。**

    国内の乗換案内サービスは停留所名を 50 音で検索できる必要があり、
    仕様書も「読み仮名の設定は必須」と明記している。

    record_id 方式と field_value 方式のどちらでも満たせるので、両方を見る
    （設計書 A-5-4）。
    """
    rows = _rows(
        ctx,
        """
        SELECT s.pk, s.stop_id, s.stop_name
          FROM stops AS s
         WHERE s.dataset_id = :ds
           AND s.stop_name IS NOT NULL
           AND s.location_type IN (0, 1, 2)
           AND NOT EXISTS (
                 SELECT 1 FROM translations AS t
                  WHERE t.dataset_id = :ds
                    AND t.table_name = 'stops'
                    AND t.field_name = 'stop_name'
                    AND t.language = :lang
                    AND (t.record_id = s.stop_id OR t.field_value = s.stop_name)
               )
         LIMIT :limit
        """,
        lang=READING_LANGUAGE,
        limit=_ROW_LIMIT,
    )
    for pk, stop_id, stop_name in rows:
        ctx.collector.error(
            Code.JP_MISSING_STOP_NAME_READING,
            f"停留所「{stop_name}」（stop_id={stop_id}）の読み仮名（{READING_LANGUAGE}）が"
            "ありません。GTFS-JP では必須です。",
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=str(stop_id),
            column_name="stop_name",
        )


def check_recommended_readings(ctx: ValidationContext) -> None:
    """読み仮名が推奨されるフィールドの欠落。

    対象は spec の `reading_fields` で「推奨」となっているものに限る。
    ルール側でフィールドを列挙しない（仕様の変更に追従できるようにする）。
    """
    for file_spec in ctx.spec.files:
        table = file_spec.table
        if table is None or table not in _TABLE_NAME_BY_TABLE:
            continue
        if not ctx.has_rows(table):
            continue

        for reading in file_spec.reading_fields:
            if reading.reading_requirement is not Requirement.RECOMMENDED:
                continue

            id_column = file_spec.primary_gtfs_id
            if id_column is None:
                continue

            rows = _rows(
                ctx,
                f"""
                SELECT e.pk, e.{id_column}, e.{reading.field}
                  FROM {table} AS e
                 WHERE e.dataset_id = :ds
                   AND e.{reading.field} IS NOT NULL
                   AND NOT EXISTS (
                         SELECT 1 FROM translations AS t
                          WHERE t.dataset_id = :ds
                            AND t.table_name = :table_name
                            AND t.field_name = :field_name
                            AND t.language = :lang
                            AND (t.record_id = e.{id_column}::text
                                 OR t.field_value = e.{reading.field})
                       )
                 LIMIT :limit
                """,  # noqa: S608 - 識別子は spec レジストリ由来
                table_name=_TABLE_NAME_BY_TABLE[table],
                field_name=reading.field,
                lang=READING_LANGUAGE,
                limit=_ROW_LIMIT,
            )
            for pk, gtfs_id, value in rows:
                ctx.collector.warning(
                    Code.JP_MISSING_RECOMMENDED_READING,
                    f"{table}.{reading.field}「{value}」（{id_column}={gtfs_id}）の"
                    f"読み仮名（{READING_LANGUAGE}）がありません。設定が推奨されます。",
                    entity_table=table,
                    entity_pk=int(pk),
                    entity_gtfs_id=str(gtfs_id),
                    column_name=reading.field,
                )


def check_english_translations(ctx: ValidationContext) -> None:
    """英語（en）の翻訳。外国人利用を想定して推奨される。

    停留所名についてのみ検査する。全フィールドを対象にすると WARNING が
    大量に出て、本当に直すべき項目が埋もれる。
    """
    if not ctx.has_rows("stops"):
        return

    missing = _rows(
        ctx,
        """
        SELECT count(*)
          FROM stops AS s
         WHERE s.dataset_id = :ds
           AND s.stop_name IS NOT NULL
           AND s.location_type IN (0, 1, 2)
           AND NOT EXISTS (
                 SELECT 1 FROM translations AS t
                  WHERE t.dataset_id = :ds
                    AND t.table_name = 'stops'
                    AND t.field_name = 'stop_name'
                    AND t.language = :lang
                    AND (t.record_id = s.stop_id OR t.field_value = s.stop_name)
               )
        """,
        lang=ENGLISH_LANGUAGE,
    )
    count = int(missing[0][0]) if missing else 0
    if count > 0:
        ctx.collector.warning(
            Code.JP_MISSING_ENGLISH_TRANSLATION,
            f"停留所名の英語訳（en）が {count} 件ありません。"
            "Google 乗換案内では英語の翻訳情報が求められます。",
            entity_table="stops",
        )


# =============================================================================
def check_shapes_required_for_continuous(ctx: ValidationContext) -> None:
    """フリー乗降が設定されているのに shapes.txt が無い（条件付必須）。

    仕様書 8.2: 「フリー乗降が可能なルートや便の場合は必須」。
    """
    if "shapes.txt" in ctx.present_files:
        return

    rows = _rows(
        ctx,
        """
        SELECT
            (SELECT count(*) FROM routes
              WHERE dataset_id = :ds
                AND (continuous_pickup IN (0, 2, 3) OR continuous_drop_off IN (0, 2, 3))),
            (SELECT count(*) FROM stop_times AS st
               JOIN trips AS t ON t.pk = st.trip_pk
              WHERE t.dataset_id = :ds
                AND (st.continuous_pickup IN (0, 2, 3)
                     OR st.continuous_drop_off IN (0, 2, 3)))
        """,
    )
    route_count, stop_time_count = (int(rows[0][0]), int(rows[0][1])) if rows else (0, 0)

    if route_count == 0 and stop_time_count == 0:
        return

    ctx.collector.error(
        Code.JP_SHAPES_REQUIRED_FOR_CONTINUOUS
        if ctx.spec.profile in JP_PROFILES
        else Code.SHAPES_REQUIRED_FOR_CONTINUOUS,
        "フリー乗降が設定されています（ルート "
        f"{route_count} 件 / 停車時刻 {stop_time_count} 件）が shapes.txt がありません。"
        "この場合 shapes.txt は必須です。",
        filename="shapes.txt",
    )


def check_networks_prohibited(ctx: ValidationContext) -> None:
    """routes.network_id があるのに networks.txt がある（条件付禁止）。

    仕様書 8.2 Fares V2: 「routes.txt に network_id が設定されている場合は禁止」。
    """
    prohibited = {"networks.txt", "route_networks.txt"} & ctx.present_files
    if not prohibited:
        return

    rows = _rows(
        ctx,
        "SELECT count(*) FROM routes WHERE dataset_id = :ds AND network_id IS NOT NULL",
    )
    if not rows or int(rows[0][0]) == 0:
        return

    ctx.collector.error(
        Code.JP_NETWORKS_PROHIBITED
        if ctx.spec.profile in JP_PROFILES
        else Code.NETWORKS_PROHIBITED,
        f"routes.txt に network_id が設定されているため、"
        f"{'・'.join(sorted(prohibited))} は作成してはいけません。",
        filename=sorted(prohibited)[0],
    )


def check_levels_required_for_elevator(ctx: ValidationContext) -> None:
    """pathways にエレベーターがあるのに levels.txt が無い（条件付必須）。"""
    if "levels.txt" in ctx.present_files:
        return
    if not ctx.has_rows("pathways"):
        return

    rows = _rows(
        ctx,
        # pathway_mode 5 = エレベーター
        "SELECT count(*) FROM pathways WHERE dataset_id = :ds AND pathway_mode = 5",
    )
    if not rows or int(rows[0][0]) == 0:
        return

    ctx.collector.error(
        Code.JP_LEVELS_REQUIRED_FOR_ELEVATOR
        if ctx.spec.profile in JP_PROFILES
        else Code.LEVELS_REQUIRED_FOR_ELEVATOR,
        f"pathways.txt にエレベーター（pathway_mode=5）が {rows[0][0]} 件ありますが "
        "levels.txt がありません。この場合 levels.txt は必須です。",
        filename="levels.txt",
    )


def check_fare_rules_required(ctx: ValidationContext) -> None:
    """均一運賃でないのに fare_rules.txt が無い（条件付必須）。

    仕様書 8.2: 「全線同額の均一運賃の場合以外は作成を必須とする」。
    運賃が 2 種類以上あれば均一運賃ではないと判断する。
    """
    if "fare_rules.txt" in ctx.present_files:
        return
    if not ctx.has_rows("fare_attributes"):
        return

    rows = _rows(
        ctx,
        "SELECT count(DISTINCT price) FROM fare_attributes WHERE dataset_id = :ds",
    )
    distinct_prices = int(rows[0][0]) if rows else 0
    if distinct_prices <= 1:
        return

    ctx.collector.error(
        Code.JP_FARE_RULES_REQUIRED,
        f"運賃が {distinct_prices} 種類あり均一運賃ではありませんが "
        "fare_rules.txt がありません。この場合 fare_rules.txt は必須です。",
        filename="fare_rules.txt",
    )


# =============================================================================
def check_parent_route_semantics(ctx: ValidationContext) -> None:
    """`jp_parent_route_id` の意味が版で異なることを通知する（設計書 A-5-0）。

    第2版までと第3版以降で「路線をまとめた方面」か「経由違いをまとめた路線」かが
    変わっている。**値の自動変換はしない**（要件51-4）。解釈の差だけ伝える。
    """
    if ctx.gtfs_jp_version not in {"jp_1", "jp_2"}:
        return

    rows = _rows(
        ctx,
        "SELECT count(*) FROM routes WHERE dataset_id = :ds AND jp_parent_route_id IS NOT NULL",
    )
    count = int(rows[0][0]) if rows else 0
    if count == 0:
        return

    ctx.collector.info(
        Code.JP_PARENT_ROUTE_ID_SEMANTICS,
        f"jp_parent_route_id が {count} 件のルートに設定されています。"
        "第2版以前と第3版以降でこの項目の意味が異なるため、"
        "第4.0版として扱う際は内容を確認してください（値は変換していません）。",
        filename="routes.txt",
        column_name="jp_parent_route_id",
    )


def check_deprecated_extension_files(ctx: ValidationContext) -> None:
    """第4.0版では作成不要な JP 拡張ファイル。

    Import 時にも INFO を出しているが、再検証でも同じ指摘が出るようにする
    （プロファイルを第4.0版へ切り替えたときに移行作業の一覧へ現れる）。
    """
    if ctx.spec.profile != "gtfs_jp_4":
        return

    legacy = {"agency_jp.txt", "office_jp.txt", "pattern_jp.txt", "routes_jp.txt"}
    present = sorted(legacy & ctx.present_files)
    for filename in present:
        ctx.collector.info(
            Code.JP_DEPRECATED_EXTENSION_FILE,
            f"{filename} は第4.0版では作成不要です。"
            "出力設定を gtfs_jp_4 にすると出力されません（データは保持されます）。",
            filename=filename,
        )


# =============================================================================
# 第4.0版の「値の設定方法」の規則（§9: 本文の「必須」の記述に従うことも適合の条件）
# =============================================================================
def check_first_last_times(ctx: ValidationContext) -> None:
    """便の最初・最後の停留所は、到着と出発の両方を同じ時刻で設定する（stop_times [JP]）。

    到着時刻の必須条件は共通ルールで検証し、ここでは出発時刻との一致を確認する。
    """
    rows = _rows(
        ctx,
        """
        WITH ranked AS (
            SELECT st.pk, t.trip_id, st.stop_sequence, st.arrival_time, st.departure_time,
                   (NULLIF(BTRIM(st.extra_fields ->> 'start_pickup_drop_off_window'), '')
                       IS NOT NULL OR
                    NULLIF(BTRIM(st.extra_fields ->> 'end_pickup_drop_off_window'), '')
                       IS NOT NULL) AS has_window,
                   row_number() OVER (PARTITION BY st.trip_pk ORDER BY st.stop_sequence) AS first_n,
                   row_number() OVER (PARTITION BY st.trip_pk
                                      ORDER BY st.stop_sequence DESC) AS last_n
              FROM stop_times AS st
              JOIN trips AS t ON t.pk = st.trip_pk
             WHERE t.dataset_id = :ds
        )
        SELECT pk, trip_id, stop_sequence, first_n = 1
          FROM ranked
         WHERE (first_n = 1 OR last_n = 1)
           AND NOT has_window
           AND arrival_time IS NOT NULL
           AND arrival_time IS DISTINCT FROM departure_time
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    )
    for pk, trip_id, sequence, is_first in rows:
        where = "最初" if is_first else "最後"
        ctx.collector.error(
            Code.JP_FIRST_LAST_TIME_MISMATCH,
            f"便 {trip_id} の{where}の停留所（順序 {sequence}）は、到着時刻と出発時刻の両方を"
            "同じ時刻で設定してください。",
            entity_table="stop_times",
            entity_pk=int(pk),
            entity_gtfs_id=str(trip_id),
        )


def check_zone_ids(ctx: ValidationContext) -> None:
    """zone_id は、ゾーン制・距離制の運賃なら乗り場に必須、乗り場以外には設定しない（stops [JP]）。

    ゾーン制・距離制かどうかは、fare_rules が origin_id / destination_id / contains_id を
    使っているかで判断する（路線ごと・均一運賃では zone_id は不要）。
    """
    zone_fares = _rows(
        ctx,
        """
        SELECT 1 FROM fare_rules
         WHERE dataset_id = :ds
           AND (origin_id IS NOT NULL OR destination_id IS NOT NULL OR contains_id IS NOT NULL)
         LIMIT 1
        """,
    )
    if zone_fares:
        for pk, stop_id, stop_name in _rows(
            ctx,
            """
            SELECT pk, stop_id, stop_name FROM stops
             WHERE dataset_id = :ds AND location_type = 0 AND (zone_id IS NULL OR zone_id = '')
             LIMIT :limit
            """,
            limit=_ROW_LIMIT,
        ):
            ctx.collector.error(
                Code.JP_ZONE_ID_REQUIRED,
                f"停留所「{stop_name}」（stop_id={stop_id}）に zone_id がありません。"
                "ゾーン制・距離制の運賃では乗り場の zone_id が必須です。",
                entity_table="stops",
                entity_pk=int(pk),
                entity_gtfs_id=str(stop_id),
                column_name="zone_id",
            )

    for pk, stop_id, location_type in _rows(
        ctx,
        """
        SELECT pk, stop_id, location_type FROM stops
         WHERE dataset_id = :ds AND location_type <> 0 AND zone_id IS NOT NULL AND zone_id <> ''
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.error(
            Code.JP_ZONE_ID_NOT_ALLOWED,
            f"stop_id={stop_id}（location_type={location_type}）に zone_id が設定されています。"
            "zone_id は乗り場（location_type 0）にだけ設定します。",
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=str(stop_id),
            column_name="zone_id",
        )


def check_parent_station(ctx: ValidationContext) -> None:
    """parent_station は location_type 2〜4 で必須、駅（1）では設定しない（第4.0版 stops）。

    第3版では parent_station は任意だったので、第4.0版のときだけ見る。
    """
    if ctx.spec.profile != "gtfs_jp_4":
        return
    for pk, stop_id, location_type in _rows(
        ctx,
        """
        SELECT pk, stop_id, location_type FROM stops
         WHERE dataset_id = :ds AND location_type IN (2, 3, 4)
           AND parent_station_pk IS NULL AND raw_parent_station IS NULL
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.error(
            Code.JP_PARENT_STATION_REQUIRED,
            f"stop_id={stop_id}（location_type={location_type}）に parent_station がありません。",
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=str(stop_id),
            column_name="parent_station",
        )
    for pk, stop_id in _rows(
        ctx,
        """
        SELECT pk, stop_id FROM stops
         WHERE dataset_id = :ds AND location_type = 1
           AND (parent_station_pk IS NOT NULL OR raw_parent_station IS NOT NULL)
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.error(
            Code.JP_PARENT_STATION_NOT_ALLOWED,
            f"駅（stop_id={stop_id}、location_type=1）に parent_station が設定されています。",
            entity_table="stops",
            entity_pk=int(pk),
            entity_gtfs_id=str(stop_id),
            column_name="parent_station",
        )


def check_route_text_color_pair(ctx: ValidationContext) -> None:
    """route_color と route_text_color は両方設定するか両方空（第4.0版 routes [JP]）。"""
    if ctx.spec.profile != "gtfs_jp_4":
        return
    for pk, route_id, color in _rows(
        ctx,
        """
        SELECT pk, route_id, route_color FROM routes
         WHERE dataset_id = :ds
           AND (coalesce(route_color, '') = '') <> (coalesce(route_text_color, '') = '')
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        missing = "route_text_color" if color else "route_color"
        ctx.collector.error(
            Code.JP_ROUTE_TEXT_COLOR_PAIR,
            f"路線 {route_id} は route_color と route_text_color の片方だけが設定されています"
            f"（{missing} が空）。両方設定するか、両方とも空にしてください。",
            entity_table="routes",
            entity_pk=int(pk),
            entity_gtfs_id=str(route_id),
            column_name=missing,
        )


def check_fixed_values(ctx: ValidationContext) -> None:
    """値が決まっている項目（agency_timezone=Asia/Tokyo、currency_type=JPY、言語=ja）。"""
    for pk, agency_id, timezone in _rows(
        ctx,
        """
        SELECT pk, agency_id, agency_timezone FROM agency
         WHERE dataset_id = :ds AND agency_timezone <> 'Asia/Tokyo'
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.error(
            Code.JP_FIXED_VALUE,
            f"事業者 {agency_id} の agency_timezone が「{timezone}」です。"
            "Asia/Tokyo にしてください。",
            entity_table="agency",
            entity_pk=int(pk),
            entity_gtfs_id=str(agency_id),
            column_name="agency_timezone",
        )
    for pk, fare_id, currency in _rows(
        ctx,
        """
        SELECT pk, fare_id, currency_type FROM fare_attributes
         WHERE dataset_id = :ds AND currency_type <> 'JPY'
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.error(
            Code.JP_FIXED_VALUE,
            f"運賃 {fare_id} の currency_type が「{currency}」です。JPY にしてください。",
            entity_table="fare_attributes",
            entity_pk=int(pk),
            entity_gtfs_id=str(fare_id),
            column_name="currency_type",
        )
    for pk, agency_id, language in _rows(
        ctx,
        """
        SELECT pk, agency_id, agency_lang FROM agency
         WHERE dataset_id = :ds AND agency_lang IS NOT NULL AND lower(agency_lang) <> 'ja'
         LIMIT :limit
        """,
        limit=_ROW_LIMIT,
    ):
        ctx.collector.warning(
            Code.JP_LANGUAGE_NOT_JA,
            f"事業者 {agency_id} の agency_lang が「{language}」です。"
            "GTFS-JP では ja を設定します。",
            entity_table="agency",
            entity_pk=int(pk),
            entity_gtfs_id=str(agency_id),
            column_name="agency_lang",
        )
    for (language,) in _rows(
        ctx,
        "SELECT feed_lang FROM feed_info WHERE dataset_id = :ds AND lower(feed_lang) <> 'ja'",
    ):
        ctx.collector.warning(
            Code.JP_LANGUAGE_NOT_JA,
            f"feed_lang が「{language}」です。GTFS-JP では ja を設定します。",
            filename="feed_info.txt",
            column_name="feed_lang",
        )


def check_short_feed_period(ctx: ValidationContext) -> None:
    """有効期間が 7 日以下のフィードは作成しない（第4.0版 第1部 Ⅰ §5）。"""
    if ctx.spec.profile != "gtfs_jp_4":
        return
    for start, end in _rows(
        ctx,
        """
        SELECT feed_start_date, feed_end_date FROM feed_info
         WHERE dataset_id = :ds AND feed_start_date IS NOT NULL AND feed_end_date IS NOT NULL
           AND feed_end_date - feed_start_date + 1 <= 7
        """,
    ):
        days = (end - start).days + 1
        ctx.collector.warning(
            Code.JP_SHORT_FEED_PERIOD,
            f"有効期間が {days} 日（{start:%Y-%m-%d}〜{end:%Y-%m-%d}）です。"
            "7 日以下のフィードは作成しないこととされています（30 日以上が望ましい）。",
            filename="feed_info.txt",
            column_name="feed_end_date",
        )


def check_language_code_case(ctx: ValidationContext) -> None:
    """言語コードの大文字・小文字の誤り（BCP47。読み仮名は `ja-Hrkt`）。

    `ja-hrkt` や `JA-HRKT` は、読み仮名の検査でも乗換案内でも読み仮名として扱われない。
    """
    expected_of = {"ja-hrkt": READING_LANGUAGE, "ja": "ja", "en": "en"}
    for language, count in _rows(
        ctx,
        """
        SELECT language, count(*) FROM translations
         WHERE dataset_id = :ds
           AND lower(language) IN ('ja-hrkt', 'ja', 'en')
           AND language NOT IN ('ja-Hrkt', 'ja', 'en')
         GROUP BY language
        """,
    ):
        expected = expected_of[str(language).lower()]
        ctx.collector.warning(
            Code.JP_LANGUAGE_CODE_CASE,
            f"translations の language「{language}」が {count} 件あります。"
            f"「{expected}」と書いてください（大文字・小文字が違うと別の言語として扱われます）。",
            filename="translations.txt",
            column_name="language",
        )


RULES = (
    check_stop_name_readings,
    check_recommended_readings,
    check_english_translations,
    check_fare_rules_required,
    check_parent_route_semantics,
    check_deprecated_extension_files,
    check_first_last_times,
    check_zone_ids,
    check_parent_station,
    check_route_text_color_pair,
    check_fixed_values,
    check_short_feed_period,
    check_language_code_case,
)
