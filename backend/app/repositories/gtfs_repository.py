"""GTFS テーブルの読み取り（API 設計 6-1）。

行を辞書へ変換する責務をここに置く。**Router や Service で `getattr` して
辞書を作らない。** 19 テーブルを 1 つの契約で返すため、変換規則が散ると
テーブルごとに応答の形が微妙に違う、という状態になる。

このモジュールが行うこと:

  1. spec の列順どおりに値を並べる（UI の列順の基準になる / 設計書 E-4）
  2. `*_pk` を `{pk, gtfs_id, 表示名}` に展開する（N+1 を作らない）
  3. 未解決参照（`raw_*`）を残す（設計書 D-1 原則2）
  4. 読み仮名・翻訳を 1 クエリでまとめて添える（設計書 A-5-4）
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import ColumnElement, Select, select, text
from sqlalchemy.orm import Session

from app.gtfs.gtfs_time import format_time
from app.gtfs.spec.types import FileSpec
from app.gtfs.tables import TABLES, TableInfo, all_references
from app.models.gtfs.optional import Translation
from app.repositories.list_query import ColumnResolver, serialize_value
from app.repositories.pagination import Page, count_statement, paginate, should_count

# GTFS の table_name（translations.txt で使う名前）→ このアプリのテーブル名。
# translations は GTFS のファイル名基準の名前を持つ（設計書 D-12）。
TRANSLATION_TABLE_NAMES: dict[str, str] = {
    "agency": "agency",
    "stops": "stops",
    "routes": "routes",
    "trips": "trips",
    "stop_times": "stop_times",
    "levels": "levels",
    "feed_info": "feed_info",
    "pathways": "pathways",
    "attributions": "attributions",
}
TABLE_TO_TRANSLATION_NAME = {value: key for key, value in TRANSLATION_TABLE_NAMES.items()}


def _row_to_dict(
    row: Any,
    resolver: ColumnResolver,
    *,
    fields: tuple[str, ...] = (),
) -> dict[str, Any]:
    """1 行を spec の列順で辞書にする。"""
    info = resolver.info
    file_spec = resolver.file_spec
    wanted = set(fields) if fields else None

    result: dict[str, Any] = {"pk": getattr(row, info.pk_attr)}

    # 親テーブルへの暗黙の参照（`stop_times.trip_id`）も展開形で返す。
    # 内部 pk を GTFS の ID として返さないため（`tables.parent_reference`）
    reference_by_field = {ref.field: ref for ref in all_references(info)}

    for spec in file_spec.fields:
        if wanted is not None and spec.name not in wanted:
            continue

        reference = reference_by_field.get(spec.name)
        if reference is not None:
            # 参照列は展開形で返す。値そのもの（pk）は `<field>_pk` に入れる
            result[f"{spec.name}_pk"] = getattr(row, reference.attr, None)
            continue

        attr_name = spec.model_attr or spec.name
        result[spec.name] = serialize_value(getattr(row, attr_name, None), spec)

    # 内部列。UI が必要とするので spec に無くても返す
    for attr in ("extra_fields", "version", "created_at", "updated_at", *info.extra_read_attrs):
        if hasattr(row, attr):
            result[attr] = getattr(row, attr)

    if info.parent_attr and hasattr(row, info.parent_attr):
        result[info.parent_attr] = getattr(row, info.parent_attr)

    # 未解決参照。値があれば「参照が壊れている」ことを意味する
    for reference in info.references:
        if reference.raw_attr and hasattr(row, reference.raw_attr):
            result[reference.raw_attr] = getattr(row, reference.raw_attr)

    return result


def _expand_references(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """`*_pk` を `{pk, gtfs_id, 表示名}` に展開する。

    **参照先ごとに 1 クエリ。** 行ごとに引くと一覧で N+1 になる
    （API 設計 6-1 でこの形を選んだ理由）。
    """
    for reference in all_references(info):
        key = f"{reference.field}_pk"
        pks = {row[key] for row in rows if row.get(key) is not None}
        if not pks:
            for row in rows:
                if key in row:
                    row[reference.field] = None
            continue

        target = TABLES.get(reference.table)
        if target is None:
            continue

        target_pk = getattr(target.model, target.pk_attr)
        columns = [target_pk]
        if target.gtfs_id_attr:
            columns.append(getattr(target.model, target.gtfs_id_attr))
        if target.display_attr and target.display_attr != target.gtfs_id_attr:
            columns.append(getattr(target.model, target.display_attr))

        found: dict[int, dict[str, Any]] = {}
        for record in session.execute(select(*columns).where(target_pk.in_(pks))).all():
            values = list(record)
            entry: dict[str, Any] = {"pk": values[0]}
            index = 1
            if target.gtfs_id_attr:
                entry[target.gtfs_id_attr] = values[index]
                index += 1
            if target.display_attr and target.display_attr != target.gtfs_id_attr:
                entry[target.display_attr] = values[index]
            found[values[0]] = entry

        for row in rows:
            pk_value = row.get(key)
            row[reference.field] = found.get(pk_value) if pk_value is not None else None


def _attach_parent_version(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """自分の version を持たない表に、親の現在の version を `version` として添える。

    `calendar` / `calendar_dates` / `stop_times` は `has_version=False` で、
    書き込み側は親（Service / Trip）の version と照合する
    （`gtfs_write_service._check_parent_version`）。フロントは一覧で受け取った
    行の `version` をそのまま次の保存・409 の上書きへ使い回す作りなので、
    ここで親の version を返さないと常に既定値（0）を送ることになり、
    実際には誰も編集していなくても毎回版数不一致になる。
    """
    if info.has_version or info.parent_attr is None or info.parent_table is None or not rows:
        return

    parent_info = TABLES.get(info.parent_table)
    if parent_info is None or not hasattr(parent_info.model, "version"):
        return

    pks = {row[info.parent_attr] for row in rows if row.get(info.parent_attr) is not None}
    if not pks:
        return

    parent_pk_col = getattr(parent_info.model, parent_info.pk_attr)
    rows_found = session.execute(
        select(parent_pk_col, parent_info.model.version).where(parent_pk_col.in_(pks))
    ).all()
    versions: dict[Any, Any] = {record[0]: record[1] for record in rows_found}

    for row in rows:
        parent_pk = row.get(info.parent_attr)
        if parent_pk in versions:
            row["version"] = versions[parent_pk]


def _attach_shape_usage(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """形状に「利用路線」と「使用便数」を添える（UI 設計 6-1）。

    **形状 ID だけでは何の経路か分からない。** `SHP0001` を見ても路線名が
    分からないため、一覧で使う代表 1 件を出す。

    **1 ページにつき 1 クエリ。** 行ごとに引くと N+1 になる（`_expand_references`
    と同じ理由）。並び替え・絞り込みは提供しない（集計値であり、全件に対する
    ORDER BY は別の仕組みが必要になる）。
    """
    if info.name != "shapes" or not rows:
        return
    if "route_label" not in rows[0] and "trip_count" not in rows[0]:
        # `fields` で絞られていて要求されていない
        return

    pks = [row["pk"] for row in rows if isinstance(row.get("pk"), int)]
    if not pks:
        return

    found = {
        int(record[0]): record
        for record in session.execute(
            text(
                """
                SELECT t.shape_pk,
                       count(*) AS trip_count,
                       count(DISTINCT r.pk) AS route_count,
                       -- 代表は route_id の昇順で 1 件。短い名前を優先し、
                       -- 無ければ長い名前、最後に ID（空欄にしない）
                       (array_agg(
                           coalesce(
                               nullif(r.route_short_name, ''),
                               nullif(r.route_long_name, ''),
                               r.route_id
                           ) ORDER BY r.route_id
                       ))[1] AS sample
                  FROM trips AS t
                  JOIN routes AS r ON r.pk = t.route_pk
                 WHERE t.shape_pk = ANY(:pks)
                 GROUP BY t.shape_pk
                """
            ),
            {"pks": pks},
        ).all()
    }

    for row in rows:
        record = found.get(row["pk"]) if isinstance(row.get("pk"), int) else None
        if record is None:
            # **使われていない形状を空欄にしない。** Export に残るのに
            # どの便からも参照されていないことが分かるようにする
            row["route_label"] = "（使用されていません）"
            row["trip_count"] = 0
            continue

        trip_count = int(record[1])
        route_count = int(record[2])
        sample = record[3] or "（路線名なし）"
        row["route_label"] = sample if route_count <= 1 else f"{sample} ほか{route_count - 1}路線"
        row["trip_count"] = trip_count


def _attach_stop_usage(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """停留所に「使用便数」を添える（UI 設計 6-1）。

    **使われていない停留所を一覧で見分けられるようにする。** インポート元で
    廃止されたが行だけ残っている、といった停留所は 0 件になる。

    `_attach_shape_usage` と同じ理由で 1 ページにつき 1 クエリ。
    """
    if info.name != "stops" or not rows:
        return
    if "trip_count" not in rows[0]:
        # `fields` で絞られていて要求されていない
        return

    pks = [row["pk"] for row in rows if isinstance(row.get("pk"), int)]
    if not pks:
        return

    found: dict[int, int] = {
        int(record[0]): int(record[1])
        for record in session.execute(
            text(
                """
                SELECT stop_pk, count(DISTINCT trip_pk) AS trip_count
                  FROM stop_times
                 WHERE stop_pk = ANY(:pks)
                 GROUP BY stop_pk
                """
            ),
            {"pks": pks},
        ).all()
    }

    for row in rows:
        pk = row.get("pk")
        row["trip_count"] = int(found.get(pk, 0)) if isinstance(pk, int) else 0


def _attach_fare_usage(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """運賃に「適用路線」を添える（UI 設計 6-1）。

    **運賃 ID だけでは何に効く運賃か分からない。** `fare_rules` を辿って
    路線名を出す。GTFS では運賃は**便に付かない**（路線とゾーンに付く）ため、
    出せるのは路線までである。

    3 つの状態を**言い分ける**のが要点である。

      路線指定    路線名（複数なら「ほかN路線」）
      ゾーン指定  `fare_rules` はあるが `route_id` が無い（対キロ運賃）
      規則なし    `fare_rules` が 1 行も無い → **未設定と分かる表示にする**
                  （均一運賃なら正常だが、対キロ運賃では入れ忘れである）

    1 ページにつき 1 クエリ（`_attach_shape_usage` と同じ理由）。
    """
    if info.name != "fare_attributes" or not rows:
        return
    if "route_label" not in rows[0]:
        return  # `fields` で絞られていて要求されていない

    pks = [row["pk"] for row in rows if isinstance(row.get("pk"), int)]
    if not pks:
        return

    found = {
        int(record[0]): record
        for record in session.execute(
            text(
                """
                SELECT fr.fare_pk,
                       count(*) AS rule_count,
                       count(DISTINCT r.pk) AS route_count,
                       (array_agg(
                           coalesce(
                               nullif(r.route_short_name, ''),
                               nullif(r.route_long_name, ''),
                               r.route_id
                           ) ORDER BY r.route_id
                       ) FILTER (WHERE r.pk IS NOT NULL))[1] AS sample
                  FROM fare_rules AS fr
                  LEFT JOIN routes AS r ON r.pk = fr.route_pk
                 WHERE fr.fare_pk = ANY(:pks)
                 GROUP BY fr.fare_pk
                """
            ),
            {"pks": pks},
        ).all()
    }

    for row in rows:
        record = found.get(row["pk"]) if isinstance(row.get("pk"), int) else None
        if record is None:
            # **未設定と分かるように書く。** 均一運賃なら正常だが、
            # 対キロ運賃では fare_rules の入れ忘れである
            row["route_label"] = "（適用規則が未設定 / 均一運賃）"
            continue

        route_count = int(record[2])
        sample = record[3]
        if route_count == 0 or sample is None:
            # 規則はあるが路線を指していない = ゾーンで決まる運賃
            row["route_label"] = "（ゾーン指定）"
            continue
        row["route_label"] = sample if route_count <= 1 else f"{sample} ほか{route_count - 1}路線"


def _attach_first_departure(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
) -> None:
    """便に「始発時刻」を添える（`stop_times` からの集計）。

    **一覧だけで発車の早い便を見分けたい**という要望のための列（`trip_id` の
    次に置く / 仕様は `derived=True` で spec 側が定める）。

    `stop_times` は数百万行規模になりうるため（`TableInfo.keyset_only`）、
    行ごとに問い合わせない。1 ページ（trips の pk 群）につき 1 クエリで、
    各便の最初の停留所（`stop_sequence` が最小）の出発時刻（無ければ到着
    時刻）をまとめて引く（`_attach_shape_usage` と同じ理由）。
    """
    if info.name != "trips" or not rows:
        return
    if "first_departure_time" not in rows[0]:
        return  # `fields` で絞られていて要求されていない

    pks = [row["pk"] for row in rows if isinstance(row.get("pk"), int)]
    if not pks:
        return

    found: dict[int, int | None] = {
        int(record[0]): record[1]
        for record in session.execute(
            text(
                """
                SELECT DISTINCT ON (trip_pk)
                       trip_pk,
                       coalesce(departure_time, arrival_time) AS time_seconds
                  FROM stop_times
                 WHERE trip_pk = ANY(:pks)
                 ORDER BY trip_pk, stop_sequence
                """
            ),
            {"pks": pks},
        ).all()
    }

    for row in rows:
        pk = row["pk"] if isinstance(row.get("pk"), int) else None
        seconds = found.get(pk) if pk is not None else None
        # **停車時刻が無い便は空欄にする。** まだ停留所を割り当てていない
        # 便（作成直後など）を、時刻 0 時と誤解させないため
        row["first_departure_time"] = format_time(seconds) if seconds is not None else None


def _attach_readings(
    session: Session,
    rows: list[dict[str, Any]],
    info: TableInfo,
    file_spec: FileSpec,
    dataset_id: int,
) -> None:
    """読み仮名・翻訳を添える（設計書 A-5-4 / API 設計 6-1）。

    GTFS-JP では読み仮名が必須で、一覧に常に出す必要がある。行ごとに
    引くと全画面で N+1 になるため、1 クエリでまとめて取る。

    translations.txt は 2 つの指定方式（`record_id` と `field_value`）を
    認めているため、**両方で突き合わせる**。
    """
    if not file_spec.reading_fields:
        return

    translation_table = TABLE_TO_TRANSLATION_NAME.get(info.name)
    if translation_table is None:
        return

    reading_fields = [item.field for item in file_spec.reading_fields]
    gtfs_id_attr = info.gtfs_id_attr

    record_ids = set()
    field_values: set[str] = set()
    for row in rows:
        if gtfs_id_attr and row.get(gtfs_id_attr) is not None:
            record_ids.add(str(row[gtfs_id_attr]))
        for name in reading_fields:
            value = row.get(name)
            if isinstance(value, str) and value:
                field_values.add(value)

    if not record_ids and not field_values:
        return

    def lookup(condition: ColumnElement[bool]) -> Select[Any]:
        return select(
            Translation.field_name,
            Translation.language,
            Translation.translation,
            Translation.record_id,
            Translation.field_value,
        ).where(
            Translation.dataset_id == dataset_id,
            Translation.table_name == translation_table,
            Translation.field_name.in_(reading_fields),
            condition,
        )

    # **2 つの方式を別々に引く。** `record_id IN … OR field_value IN …` と 1 文に
    # すると、どちらの索引（`ix_translations_record_lookup` / `_value_lookup`）も
    # 条件に使えず、Dataset 内の訳語を全件たどって絞り込む（停留所 3 万件の
    # Dataset で 1 ページ 0.3 秒台）。
    statements = []
    if record_ids:
        statements.append(lookup(Translation.record_id.in_(record_ids)))
    if field_values:
        statements.append(lookup(Translation.field_value.in_(field_values)))

    by_record: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    by_value: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)

    found = [item for statement in statements for item in session.execute(statement)]
    for field_name, language, translation, record_id, field_value in found:
        if record_id:
            by_record[(str(record_id), field_name)][language] = translation
        elif field_value:
            by_value[(field_value, field_name)][language] = translation

    for row in rows:
        readings: dict[str, dict[str, str]] = {}
        record_key = str(row[gtfs_id_attr]) if gtfs_id_attr and row.get(gtfs_id_attr) else None

        for name in reading_fields:
            entry: dict[str, str] = {}
            # `record_id` 方式が優先（設計書 A-5-4）
            if record_key is not None:
                entry.update(by_record.get((record_key, name), {}))
            value = row.get(name)
            if isinstance(value, str) and value:
                for language, translation in by_value.get((value, name), {}).items():
                    entry.setdefault(language, translation)
            if entry:
                readings[name] = entry

        row["readings"] = readings


def serialize_rows(
    session: Session,
    rows: list[Any],
    resolver: ColumnResolver,
    *,
    dataset_id: int,
    fields: tuple[str, ...] = (),
    with_readings: bool = True,
) -> list[dict[str, Any]]:
    """モデル行の一覧を API 応答の辞書へ変換する。"""
    serialized = [_row_to_dict(row, resolver, fields=fields) for row in rows]
    if not serialized:
        return serialized

    _expand_references(session, serialized, resolver.info)
    _attach_parent_version(session, serialized, resolver.info)
    _attach_shape_usage(session, serialized, resolver.info)
    _attach_stop_usage(session, serialized, resolver.info)
    _attach_fare_usage(session, serialized, resolver.info)
    _attach_first_departure(session, serialized, resolver.info)
    if with_readings:
        _attach_readings(session, serialized, resolver.info, resolver.file_spec, dataset_id)
    return serialized


def fetch_page(
    session: Session,
    statement: Select[Any],
    *,
    page: int,
    page_size: int,
    estimated_rows: int | None,
    has_filters: bool,
) -> Page[Any]:
    """オフセットページングで 1 ページ取る。

    `total` を返すかどうかの判断は `should_count` に委ねる（API 設計 1-6）。
    フィルタなしなら行数キャッシュを使えるので、その場合も COUNT は打たない。
    """
    if not has_filters:
        result = paginate(session, statement, page=page, page_size=page_size, count=False)
        # フィルタが無ければ全行数 = キャッシュ値（設計書 E-3）
        return Page(
            items=result.items,
            page=result.page,
            page_size=result.page_size,
            total=estimated_rows,
            has_more=result.has_more,
        )

    count = should_count(estimated_rows)
    return paginate(session, statement, page=page, page_size=page_size, count=count)


def fetch_keyset(
    session: Session,
    statement: Select[Any],
    *,
    page_size: int,
) -> tuple[list[Any], bool]:
    """キーセットページングで 1 ページ取る。戻り値は (行, 次があるか)。"""
    rows = list(session.scalars(statement.limit(page_size + 1)).unique().all())
    has_more = len(rows) > page_size
    return rows[:page_size], has_more


def count_rows(session: Session, statement: Select[Any]) -> int:
    return count_statement(session, statement)


__all__ = [
    "TABLE_TO_TRANSLATION_NAME",
    "TRANSLATION_TABLE_NAMES",
    "count_rows",
    "fetch_keyset",
    "fetch_page",
    "serialize_rows",
]
