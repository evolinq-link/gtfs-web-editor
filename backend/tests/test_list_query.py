"""一覧クエリの解釈と SQL 化のテスト（API 設計 1-6）。

DB を使わない単体テスト。**ホワイトリスト照合が効いていること**が主眼である。
列名を文字列で受ける API は、そこが抜けると任意の列で並び替え・絞り込みが
できてしまう。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.api.params import (
    Op,
    parse_fields,
    parse_filter_value,
    parse_filters,
    parse_sort,
)
from app.errors import AppError
from app.gtfs.spec import get_spec
from app.gtfs.tables import RESOURCES, TABLES, GtfsResource
from app.repositories.list_query import (
    ColumnResolver,
    allowed_op_names,
    build_filter,
    build_keyword_filter,
    build_sort,
)


def resolver_for(table: str, profile: str = "gtfs_jp_4") -> ColumnResolver:
    info = TABLES[table]
    file_spec = get_spec(profile).get_table(table) or info.virtual_spec
    assert file_spec is not None
    return ColumnResolver(info=info, file_spec=file_spec)


# =============================================================================
# 登録簿と spec の整合
# =============================================================================
def test_resource_enum_matches_registry() -> None:
    """**列挙とテーブル登録簿がずれていないこと。**

    URL のリソース名は列挙で受ける（未知の名前をルーティング段階で弾くため）。
    登録簿に足したのに列挙へ入れ忘れると、そのテーブルだけ API から見えない
    という分かりにくい欠落になる。
    """
    enum_values = {item.value for item in GtfsResource}
    registry = {name for name in RESOURCES if not name.startswith("jp/")}

    assert enum_values == registry


def test_every_table_has_a_spec() -> None:
    """登録簿の全テーブルに列定義があること。

    `services` は GTFS のファイルに対応しない内部テーブル（設計書 D-7）で、
    列定義を登録簿側（`virtual_spec`）に持つ。どちらかで必ず引けること。
    """
    spec = get_spec("gtfs_jp_3")
    for name, info in TABLES.items():
        found = spec.get_table(name) or info.virtual_spec
        assert found is not None, f"{name} の列定義がありません"


def test_virtual_tables_are_only_the_receptacles() -> None:
    """内部テーブルは `services` と `shapes` だけであること。

    どちらも「GTFS に ID の実体を定義するファイルが無い」ために設けた受け皿
    （設計書 D-7 / D-8）。GTFS ファイルに対応するテーブルの列定義を登録簿側へ
    書き始めると、spec レジストリが唯一の真実でなくなる（設計書 B-3）。
    """
    virtual = {name for name, info in TABLES.items() if info.virtual_spec is not None}

    assert virtual == {"services", "shapes"}


def test_registry_references_point_to_known_tables() -> None:
    for info in TABLES.values():
        for reference in info.references:
            assert reference.table in TABLES, (
                f"{info.name}.{reference.field} の参照先 {reference.table} が登録簿にありません"
            )


def test_registry_attributes_exist_on_models() -> None:
    """登録簿が挙げる属性がモデルに実在すること。

    綴り間違いは実行時まで見つからない（`getattr(..., None)` で静かに
    None になる）ため、ここで固定する。
    """
    for info in TABLES.values():
        assert hasattr(info.model, info.pk_attr), f"{info.name}.{info.pk_attr}"
        for attr in (info.display_attr, info.gtfs_id_attr, info.parent_attr, info.geometry_attr):
            if attr is not None:
                assert hasattr(info.model, attr), f"{info.name}.{attr}"
        for reference in info.references:
            assert hasattr(info.model, reference.attr), f"{info.name}.{reference.attr}"
            if reference.raw_attr:
                assert hasattr(info.model, reference.raw_attr), f"{info.name}.{reference.raw_attr}"


# =============================================================================
# sort の解釈
# =============================================================================
def test_parse_sort_reads_direction() -> None:
    keys = parse_sort("-stop_name,stop_id")

    assert [(key.column, key.descending) for key in keys] == [
        ("stop_name", True),
        ("stop_id", False),
    ]


def test_parse_sort_rejects_empty_element() -> None:
    with pytest.raises(AppError) as exc_info:
        parse_sort("stop_id,,stop_name")

    assert exc_info.value.code == "VALIDATION_ERROR"


def test_parse_sort_rejects_duplicate_column() -> None:
    """同じ列を 2 回書くと後ろが無意味になる。黙って無視しない。"""
    with pytest.raises(AppError):
        parse_sort("stop_id,-stop_id")


def test_sort_rejects_column_outside_whitelist() -> None:
    """**spec に無い列で並び替えできない。**

    ここが抜けると `sort=password_hash` のような指定が通ってしまう。
    """
    resolver = resolver_for("stops")

    with pytest.raises(AppError) as exc_info:
        build_sort(resolver, parse_sort("created_by"))

    assert exc_info.value.code == "VALIDATION_ERROR"
    assert "sortable_columns" in exc_info.value.details


def test_sort_rejects_unknown_column() -> None:
    resolver = resolver_for("stops")

    with pytest.raises(AppError):
        build_sort(resolver, parse_sort("no_such_column"))


def test_sort_falls_back_to_default_order() -> None:
    """指定が無ければ登録簿の既定順。**必ず tie-break が入る**。"""
    resolver = resolver_for("stops")

    order = build_sort(resolver, ())

    # stop_id, pk（既定）+ pk（tie-break）
    assert len(order) >= 2


def test_sort_appends_unique_tie_break() -> None:
    """一意でない列だけを指定しても、末尾に pk が足されること。

    無いと OFFSET ページングで同じ行が 2 ページに現れる。
    """
    resolver = resolver_for("stops")

    order = build_sort(resolver, parse_sort("stop_name"))

    assert len(order) == 2
    assert "pk" in str(order[-1])


# =============================================================================
# fields の解釈
# =============================================================================
def test_parse_fields_removes_duplicates_and_keeps_order() -> None:
    assert parse_fields("pk,stop_id,pk,stop_name") == ("pk", "stop_id", "stop_name")


def test_parse_fields_rejects_empty_element() -> None:
    with pytest.raises(AppError):
        parse_fields("pk,,stop_id")


# =============================================================================
# フィルタの解釈
# =============================================================================
def test_parse_filter_defaults_to_eq() -> None:
    expr = parse_filter_value("stop_id", "23_1")

    assert expr.op is Op.EQ
    assert expr.values == ("23_1",)


def test_parse_filter_reads_operator() -> None:
    expr = parse_filter_value("stop_name", "contains:市役所")

    assert expr.op is Op.CONTAINS
    assert expr.values == ("市役所",)


def test_parse_filter_rejects_unknown_operator() -> None:
    with pytest.raises(AppError) as exc_info:
        parse_filter_value("stop_name", "regex:^市")

    assert "allowed_ops" in exc_info.value.details


def test_parse_filter_splits_in_values() -> None:
    expr = parse_filter_value("route_type", "in:3,700")

    assert expr.values == ("3", "700")


def test_parse_filter_honours_escaped_comma() -> None:
    r"""`\,` は値の一部。カンマを含む停留所名が実在する。"""
    expr = parse_filter_value("stop_name", "in:市役所\\,前,中央病院")

    assert expr.values == ("市役所,前", "中央病院")


def test_parse_filter_between_requires_two_values() -> None:
    with pytest.raises(AppError):
        parse_filter_value("start_date", "between:20260401")


def test_parse_filter_isnull_accepts_bare_form() -> None:
    expr = parse_filter_value("zone_id", "isnull:")

    assert expr.values == ("true",)


def test_parse_filters_skips_reserved_params() -> None:
    filters = parse_filters(
        {"page": "2", "page_size": "50", "sort": "-stop_id", "q": "市", "stop_code": "eq:A"}
    )

    assert [expr.column for expr in filters] == ["stop_code"]


# =============================================================================
# フィルタの SQL 化
# =============================================================================
def test_filter_rejects_column_outside_spec() -> None:
    """**spec に無い列では絞り込めない。**

    `created_by` はモデルには存在するが GTFS の列ではない。ここが抜けると
    内部列を条件に使えてしまう。
    """
    resolver = resolver_for("stops")

    with pytest.raises(AppError) as exc_info:
        build_filter(resolver, parse_filter_value("created_by", "eq:1"), dataset_id=1)

    assert exc_info.value.code == "VALIDATION_ERROR"
    assert "filterable_columns" in exc_info.value.details


def test_filter_rejects_column_marked_not_filterable() -> None:
    """spec が `filterable=False` とした列を拒否すること。"""
    resolver = resolver_for("stops")
    not_filterable = [f.name for f in resolver.file_spec.fields if not f.filterable]

    if not not_filterable:
        pytest.skip("stops に filterable=False の列が無い")

    with pytest.raises(AppError):
        build_filter(resolver, parse_filter_value(not_filterable[0], "eq:x"), dataset_id=1)


def test_filter_rejects_operator_not_allowed_for_type() -> None:
    """数値列に contains は使えない（API 設計 1-6 の型別許可表）。"""
    resolver = resolver_for("stops")

    with pytest.raises(AppError) as exc_info:
        build_filter(resolver, parse_filter_value("stop_lat", "contains:35"), dataset_id=1)

    assert exc_info.value.details["op"] == "contains"


def test_filter_rejects_enum_range_operator() -> None:
    resolver = resolver_for("stops")

    with pytest.raises(AppError):
        build_filter(resolver, parse_filter_value("location_type", "gt:1"), dataset_id=1)


def test_filter_coerces_gtfs_time_to_seconds() -> None:
    """**GTFS 時刻を文字列比較させない。**

    DB は秒の整数で保持している（設計書 D-1 原則3）。`25:00:00` を文字列で
    比較すると深夜便の絞り込みが成立しない。
    """
    resolver = resolver_for("stop_times")

    condition = build_filter(
        resolver, parse_filter_value("arrival_time", "gte:25:00:00"), dataset_id=1
    )

    compiled = condition.compile(compile_kwargs={"literal_binds": True})
    assert "90000" in str(compiled)


def test_filter_coerces_date() -> None:
    resolver = resolver_for("calendar")

    condition = build_filter(
        resolver, parse_filter_value("start_date", "gte:20260401"), dataset_id=1
    )

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "2026-04-01" in compiled


def test_filter_rejects_unparseable_value() -> None:
    resolver = resolver_for("stops")

    with pytest.raises(AppError) as exc_info:
        build_filter(resolver, parse_filter_value("stop_lat", "eq:あ"), dataset_id=1)

    assert exc_info.value.details["field"] == "stop_lat"


def test_filter_escapes_like_metacharacters() -> None:
    """`%` を含む値で全件一致にならないこと。"""
    resolver = resolver_for("stops")

    condition = build_filter(
        resolver, parse_filter_value("stop_name", "contains:100%"), dataset_id=1
    )

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "100\\%" in compiled


def test_reference_column_filter_matches_gtfs_id() -> None:
    """**`route_id=eq:R1` は GTFS の route_id を指す。**

    列名が GTFS の名前なので、値も GTFS の値で受けるのが利用者の期待である。
    DB 上は内部 FK なので副問い合わせに変換する。ここで `route_pk = 'R1'` を
    生成すると「operator does not exist: bigint = character varying」で 500 になる。
    """
    resolver = resolver_for("trips")

    condition = build_filter(resolver, parse_filter_value("route_id", "eq:R1"), dataset_id=1)

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "route_pk IN" in compiled
    assert "routes.route_id" in compiled
    assert "'R1'" in compiled


def test_reference_pk_alias_filters_internal_fk() -> None:
    """`route_id_pk=eq:158` は内部 FK を整数で絞り込む（UI 用）。"""
    resolver = resolver_for("trips")

    condition = build_filter(resolver, parse_filter_value("route_id_pk", "eq:158"), dataset_id=1)

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "route_pk = 158" in compiled


def test_reference_pk_alias_rejects_non_integer() -> None:
    resolver = resolver_for("trips")

    with pytest.raises(AppError):
        build_filter(resolver, parse_filter_value("route_id_pk", "eq:R1"), dataset_id=1)


def test_reference_isnull_finds_unresolved_rows() -> None:
    """`route_id=isnull:true` は参照が無い / 未解決の行（設計書 D-1 原則2）。"""
    resolver = resolver_for("trips")

    condition = build_filter(resolver, parse_filter_value("route_id", "isnull:true"), dataset_id=1)

    assert "route_pk IS NULL" in str(condition)


def test_reference_contains_searches_gtfs_id() -> None:
    resolver = resolver_for("trips")

    condition = build_filter(
        resolver, parse_filter_value("route_id", "contains:幹線"), dataset_id=1
    )

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "lower(routes.route_id)" in compiled.lower()


# =============================================================================
# キーワード検索
# =============================================================================
def test_keyword_filter_covers_spec_columns() -> None:
    resolver = resolver_for("stops")

    condition = build_keyword_filter(resolver, "市役所", dataset_id=1)

    assert condition is not None
    rendered = str(condition)
    for column in ("stop_id", "stop_name", "stop_code"):
        assert column in rendered


def test_keyword_filter_is_none_without_search_columns() -> None:
    """検索対象列を宣言していないテーブルでは無効化する。

    全 TEXT 列を OR で引く実装にすると索引が使われず、数万行で遅くなる。
    （現在の全テーブルは検索対象を持つため、ここでは宣言を外して確かめる）
    """
    resolver = resolver_for("calendar_dates")
    without_search = ColumnResolver(
        info=resolver.info,
        file_spec=replace(resolver.file_spec, keyword_search_columns=()),
    )

    assert build_keyword_filter(without_search, "20260401", dataset_id=1) is None


def test_keyword_filter_ignores_blank() -> None:
    resolver = resolver_for("stops")

    assert build_keyword_filter(resolver, "   ", dataset_id=1) is None


# =============================================================================
# spec が公開する演算子
# =============================================================================
def test_allowed_op_names_match_type() -> None:
    file_spec = get_spec("gtfs_jp_4").get_table("stops")
    assert file_spec is not None
    fields = file_spec.field_map()

    assert "contains" in allowed_op_names(fields["stop_name"])
    assert "contains" not in allowed_op_names(fields["stop_lat"])
    assert "between" in allowed_op_names(fields["stop_lat"])
    assert set(allowed_op_names(fields["location_type"])) == {"eq", "ne", "in", "isnull"}


def test_internal_pk_filter_is_coerced_to_integer() -> None:
    """**`pk` は整数として比較する。**

    spec に無い内部列なので型情報が無い。文字列のまま渡すと PostgreSQL が
    `bigint = character varying` で落ちて 500 になる（参照列で実際に踏んだ）。
    """
    resolver = resolver_for("trips")

    condition = build_filter(resolver, parse_filter_value("pk", "eq:123"), dataset_id=1)

    compiled = str(condition.compile(compile_kwargs={"literal_binds": True}))
    assert "pk = 123" in compiled


def test_internal_pk_filter_rejects_non_integer() -> None:
    resolver = resolver_for("trips")

    with pytest.raises(AppError):
        build_filter(resolver, parse_filter_value("pk", "eq:abc"), dataset_id=1)
