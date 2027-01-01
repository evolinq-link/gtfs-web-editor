"""一覧クエリの組み立て（API 設計 1-6）。

`app/api/params.py` が解釈した「文法として正しい指定」を受け取り、
**spec レジストリのホワイトリストと照合してから** SQL にする。

  文法（params）→ 意味（ここ）→ SQL

ホワイトリスト照合をここに置くのが重要である。列名を文字列で受けて
`getattr(model, name)` する実装は、`sort=password_hash` のような指定や
存在しない列での 500 を招く。**spec に `sortable: true` と書かれた列だけが
並び替えに使える**という規則を 1 箇所で強制する。
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, String, and_, cast, or_, select
from sqlalchemy.orm import InstrumentedAttribute

from app.api.params import FilterExpr, Op, SortKey
from app.errors import ValidationError
from app.gtfs.gtfs_time import GtfsDateError, GtfsTimeError, parse_date, parse_time
from app.gtfs.spec.types import FieldSpec, FieldType, FileSpec
from app.gtfs.tables import Reference, TableInfo, all_references

# 型ごとに許可する演算子（API 設計 1-6 の表）
_STRING_OPS = frozenset({Op.EQ, Op.NE, Op.CONTAINS, Op.STARTS, Op.ENDS, Op.IN, Op.ISNULL})
_ORDERED_OPS = frozenset({Op.EQ, Op.NE, Op.LT, Op.LTE, Op.GT, Op.GTE, Op.BETWEEN, Op.IN, Op.ISNULL})
_ENUM_OPS = frozenset({Op.EQ, Op.NE, Op.IN, Op.ISNULL})
_BOOL_OPS = frozenset({Op.EQ})

_OPS_BY_TYPE: dict[FieldType, frozenset[Op]] = {
    FieldType.TEXT: _STRING_OPS,
    FieldType.ID: _STRING_OPS,
    FieldType.FOREIGN_ID: _STRING_OPS,
    FieldType.URL: _STRING_OPS,
    FieldType.EMAIL: _STRING_OPS,
    FieldType.PHONE: _STRING_OPS,
    FieldType.COLOR: _STRING_OPS,
    FieldType.LANGUAGE: _STRING_OPS,
    FieldType.TIMEZONE: _STRING_OPS,
    FieldType.CURRENCY_CODE: _STRING_OPS,
    FieldType.INTEGER: _ORDERED_OPS,
    FieldType.FLOAT: _ORDERED_OPS,
    FieldType.LATITUDE: _ORDERED_OPS,
    FieldType.LONGITUDE: _ORDERED_OPS,
    FieldType.CURRENCY_AMOUNT: _ORDERED_OPS,
    FieldType.DATE: _ORDERED_OPS,
    FieldType.TIME: _ORDERED_OPS,
    FieldType.ENUM: _ENUM_OPS,
}


def allowed_ops(spec: FieldSpec) -> frozenset[Op]:
    return _OPS_BY_TYPE.get(spec.type, _STRING_OPS)


def allowed_op_names(spec: FieldSpec) -> list[str]:
    """`/api/spec/tables` が返す `filter_ops`。UI の演算子メニューを生成する。"""
    if not spec.filterable:
        return []
    ordered = [
        Op.EQ,
        Op.NE,
        Op.LT,
        Op.LTE,
        Op.GT,
        Op.GTE,
        Op.CONTAINS,
        Op.STARTS,
        Op.ENDS,
        Op.IN,
        Op.BETWEEN,
        Op.ISNULL,
    ]
    permitted = allowed_ops(spec)
    return [op.value for op in ordered if op in permitted]


# -----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ColumnResolver:
    """spec の列名 → モデル属性。

    spec の列名は GTFS の CSV 列名（`parent_station`）で、モデル属性は
    内部 FK（`parent_station_pk`）である。この対応は `FieldSpec.model_attr`
    が持つ。**ここを通さずに `getattr` するコードを書かないこと。**
    """

    info: TableInfo
    file_spec: FileSpec

    def field(self, column: str) -> FieldSpec | None:
        return self.file_spec.field_map().get(column)

    def reference(self, column: str) -> Reference | None:
        """参照列（`route_id` など）の展開定義。

        親テーブルへの暗黙の参照（`stop_times.trip_id`）も含める。含めないと
        `trip_id=eq:T1` が内部 pk との比較になり SQL が壊れる。
        """
        for item in all_references(self.info):
            if item.field == column:
                return item
        return None

    def pk_alias(self, column: str) -> Reference | None:
        """`route_id_pk` のような内部 FK 直接指定。

        UI は Route を選んだ時点で pk を持っているので、GTFS ID を引き直さずに
        絞り込めるこの形を使う。人が URL を書くときは GTFS ID 形式を使う。
        """
        if not column.endswith("_pk"):
            return None
        return self.reference(column.removesuffix("_pk"))

    def attribute(self, column: str) -> InstrumentedAttribute[Any] | None:
        """列名に対応するモデル属性。**spec に無い列は解決しない。**

        `getattr(model, column)` へ素通しすると、GTFS の列ではない内部列
        （`created_by` / `updated_at` など）を並び替えや絞り込みに使えてしまう。
        許すのは spec の列と、ページングに必要な内部列（`pk` と親 FK）だけ。
        """
        spec = self.field(column)

        if spec is None:
            internal = {self.info.pk_attr, "pk"}
            if self.info.parent_attr:
                internal.add(self.info.parent_attr)
            if column not in internal:
                return None
            attr_name = column
        else:
            attr_name = spec.model_attr or column

        attribute = getattr(self.info.model, attr_name, None)
        if isinstance(attribute, InstrumentedAttribute):
            return attribute
        return None

    def sortable_columns(self) -> list[str]:
        """並び替えに使える列。

        spec の `sortable` に加えて、内部列である `pk` を許す。安定した
        ページングのために最後の tie-break として必要である。
        """
        columns = [f.name for f in self.file_spec.fields if f.sortable]
        columns.append("pk")
        if self.info.parent_attr:
            columns.append(self.info.parent_attr)
        return columns


# -----------------------------------------------------------------------------
def _coerce(spec: FieldSpec | None, raw: str, column: str) -> Any:
    """フィルタ値を列の型へ変換する。

    **GTFS 時刻と日付を文字列比較させない。** DB では時刻は秒の整数、日付は
    DATE で保持している（設計書 D-1 原則3）。`arrival_time=gte:25:00:00` を
    文字列のまま渡すと比較が成立しない。

    spec に無い列（`pk` と親 FK）は BIGINT なので整数へ変換する。文字列のまま
    渡すと PostgreSQL が `bigint = character varying` で落ちる（500 になる）。
    """
    if spec is None:
        text = raw.strip()
        try:
            return int(text)
        except ValueError as exc:
            raise ValidationError(
                f"{column} には整数を指定してください。",
                details={"field": column, "value": raw},
            ) from exc

    text = raw.strip()

    try:
        match spec.type:
            case FieldType.INTEGER | FieldType.ENUM:
                return int(text)
            case FieldType.FLOAT | FieldType.LATITUDE | FieldType.LONGITUDE:
                return float(text)
            case FieldType.CURRENCY_AMOUNT:
                return float(text)
            case FieldType.TIME:
                return parse_time(text)
            case FieldType.DATE:
                return parse_date(text)
            case _:
                return raw
    except (ValueError, GtfsTimeError, GtfsDateError) as exc:
        raise ValidationError(
            f"{column} の値が {spec.type.value} として解釈できません: {raw!r}",
            details={"field": column, "value": raw, "type": spec.type.value},
        ) from exc


def _escape_like(value: str) -> str:
    """LIKE のメタ文字を無効化する。

    停留所名に `%` や `_` を含むフィードは実在する。エスケープしないと
    `contains:100%` が全件一致になる。
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# 単純な比較演算子。SQLAlchemy の演算子オーバーロードは戻り値の型が
# `Any` になるため、ここで 1 度だけ型を確定させる。
_COMPARISONS: dict[Op, Callable[[Any, Any], Any]] = {
    Op.EQ: operator.eq,
    Op.NE: operator.ne,
    Op.LT: operator.lt,
    Op.LTE: operator.le,
    Op.GT: operator.gt,
    Op.GTE: operator.ge,
}


def _compare(attribute: InstrumentedAttribute[Any], op: Op, value: Any) -> ColumnElement[bool]:
    condition: ColumnElement[bool] = _COMPARISONS[op](attribute, value)
    return condition


def _column(model: type[Any], attr: str) -> InstrumentedAttribute[Any]:
    """モデル属性を型付きで取り出す。

    `getattr` の戻り値は `Any` なので、そのまま条件式に使うと型が消える。
    ここで 1 度だけ型を確定させ、呼び出し側の条件式を型検査の対象に保つ。
    """
    attribute: InstrumentedAttribute[Any] = getattr(model, attr)
    return attribute


def _string_condition(
    attribute: InstrumentedAttribute[Any], expr: FilterExpr
) -> ColumnElement[bool]:
    """文字列に対する条件。参照先の GTFS ID にも同じ規則を使う。"""
    match expr.op:
        case Op.CONTAINS:
            return attribute.ilike(f"%{_escape_like(expr.values[0])}%", escape="\\")
        case Op.STARTS:
            return attribute.ilike(f"{_escape_like(expr.values[0])}%", escape="\\")
        case Op.ENDS:
            return attribute.ilike(f"%{_escape_like(expr.values[0])}", escape="\\")
        case Op.IN:
            return attribute.in_(list(expr.values))
        case _:
            return _compare(attribute, expr.op, expr.values[0])


def _reference_filter(
    resolver: ColumnResolver,
    reference: Reference,
    expr: FilterExpr,
    dataset_id: int,
) -> ColumnElement[bool]:
    """参照列のフィルタ（API 設計 6-1）。

    **`route_id=eq:R1` は「GTFS の route_id が R1」を意味する。** 列名が
    GTFS の名前なので、値も GTFS の値で受けるのが利用者の期待である。
    DB 上は内部 FK（`route_pk`）なので、参照先を引く副問い合わせに変換する。

    内部 pk で直接絞りたい場合は `route_id_pk=eq:158` を使う（UI 向け）。
    """
    from app.gtfs.tables import TABLES

    fk = _column(resolver.info.model, reference.attr)
    target = TABLES.get(reference.table)

    if expr.op is Op.ISNULL:
        # 参照が無い（未設定）または未解決の行を探す用途
        return fk.is_(None) if expr.values[0] == "true" else fk.isnot(None)

    if target is None or target.gtfs_id_attr is None:
        raise ValidationError(
            f"{expr.column} では絞り込みできません（参照先に GTFS ID がありません）。",
            details={"field": expr.column, "reference_table": reference.table},
        )

    gtfs_id = _column(target.model, target.gtfs_id_attr)
    target_pk = _column(target.model, target.pk_attr)

    inner = select(target_pk).where(
        target.model.dataset_id == dataset_id,
        _string_condition(gtfs_id, expr),
    )
    return fk.in_(inner)


def build_filter(
    resolver: ColumnResolver, expr: FilterExpr, *, dataset_id: int
) -> ColumnElement[bool]:
    """1 つのフィルタを SQL 条件へ変換する。"""
    pk_alias = resolver.pk_alias(expr.column)
    if pk_alias is not None:
        # `route_id_pk=eq:158`。内部 FK を整数として比較する
        fk = _column(resolver.info.model, pk_alias.attr)
        if expr.op is Op.ISNULL:
            return fk.is_(None) if expr.values[0] == "true" else fk.isnot(None)
        try:
            if expr.op is Op.IN:
                return fk.in_([int(value) for value in expr.values])
            return _compare(fk, expr.op, int(expr.values[0]))
        except ValueError as exc:
            raise ValidationError(
                f"{expr.column} には内部 pk（整数）を指定してください。",
                details={"field": expr.column, "value": expr.values[0]},
            ) from exc

    spec = resolver.field(expr.column)
    reference = resolver.reference(expr.column)
    attribute = resolver.attribute(expr.column)

    if reference is not None and spec is not None and spec.filterable:
        return _reference_filter(resolver, reference, expr, dataset_id)

    if attribute is None or (spec is not None and not spec.filterable):
        raise ValidationError(
            f"{expr.column} では絞り込みできません。",
            details={
                "field": expr.column,
                "filterable_columns": sorted(
                    f.name for f in resolver.file_spec.fields if f.filterable
                ),
            },
        )

    if spec is not None and expr.op not in allowed_ops(spec):
        raise ValidationError(
            f"{expr.column} に {expr.op.value} は使えません。",
            details={
                "field": expr.column,
                "op": expr.op.value,
                "allowed_ops": allowed_op_names(spec),
            },
        )

    if expr.op in _COMPARISONS:
        return _compare(attribute, expr.op, _coerce(spec, expr.values[0], expr.column))

    match expr.op:
        case Op.ISNULL:
            return attribute.is_(None) if expr.values[0] == "true" else attribute.isnot(None)
        case Op.BETWEEN:
            low = _coerce(spec, expr.values[0], expr.column)
            high = _coerce(spec, expr.values[1], expr.column)
            return attribute.between(low, high)
        case Op.IN:
            values = [_coerce(spec, item, expr.column) for item in expr.values]
            return attribute.in_(values)
        case Op.CONTAINS:
            return attribute.ilike(f"%{_escape_like(expr.values[0])}%", escape="\\")
        case Op.STARTS:
            return attribute.ilike(f"{_escape_like(expr.values[0])}%", escape="\\")
        case Op.ENDS:
            return attribute.ilike(f"%{_escape_like(expr.values[0])}", escape="\\")

    # Op を網羅しているので到達しない
    raise ValidationError(f"未対応の演算子です: {expr.op.value}")


def build_keyword_filter(
    resolver: ColumnResolver, keyword: str, *, dataset_id: int
) -> ColumnElement[bool] | None:
    """`q` の横断検索。対象列は spec の `keyword_search_columns`。

    対象列をテーブルごとに spec で宣言させているのは、全 TEXT 列を OR で
    引くと索引が使われず、数万行で遅くなるためである。
    """
    keyword = keyword.strip()
    if not keyword:
        return None

    columns = resolver.file_spec.keyword_search_columns
    if not columns:
        return None

    pattern = f"%{_escape_like(keyword)}%"
    conditions: list[ColumnElement[bool]] = []
    for name in columns:
        reference = resolver.reference(name)
        if reference is not None:
            expr = FilterExpr(name, Op.CONTAINS, (keyword,))
            conditions.append(_reference_filter(resolver, reference, expr, dataset_id))
            continue
        attribute = resolver.attribute(name)
        if attribute is not None:
            expression = (
                attribute if isinstance(attribute.type, String) else cast(attribute, String)
            )
            conditions.append(expression.ilike(pattern, escape="\\"))

    if not conditions:
        return None
    return or_(*conditions)


def _computed_sort_expression(info: TableInfo, column: str) -> ColumnElement[Any] | None:
    """列が実際のモデル属性ではない、集計値の並び替え式。

    `stops.trip_count`（使用便数）・`shapes.route_label`（利用路線）は
    一覧のページ分だけを後から集計する値で、モデルの列ではない
    （`gtfs_repository._attach_stop_usage` / `_attach_shape_usage`）。
    全件を対象に並び替えるには SQL の式そのものが要る。**相関サブクエリ
    1 つに閉じる。** どちらも参照先（`stop_times.stop_pk` / `trips.shape_pk`）
    に索引があるため、行ごとの実行でも十分速い。
    """
    if info.name == "stops" and column == "trip_count":
        from sqlalchemy import func, select

        from app.models.gtfs.core import StopTime

        return (
            select(func.count(func.distinct(StopTime.trip_pk)))
            .where(StopTime.stop_pk == info.model.pk)
            .correlate(info.model)
            .scalar_subquery()
        )
    if info.name == "shapes" and column == "route_label":
        from sqlalchemy import func, select

        from app.models.gtfs.core import Route, Trip

        # `gtfs_repository._attach_shape_usage` の代表選出（route_id 昇順の
        # 1 件、短い名前優先）と同じ規則。並び替えは代表の文字列だけで足りる
        # （「ほか n 路線」の件数までは反映しない）。
        return (
            select(
                func.coalesce(
                    func.nullif(Route.route_short_name, ""),
                    func.nullif(Route.route_long_name, ""),
                    Route.route_id,
                )
            )
            .select_from(Trip)
            .join(Route, Route.pk == Trip.route_pk)
            .where(Trip.shape_pk == info.model.pk)
            .order_by(Route.route_id)
            .limit(1)
            .correlate(info.model)
            .scalar_subquery()
        )
    return None


def build_sort(resolver: ColumnResolver, keys: tuple[SortKey, ...]) -> list[Any]:
    """`sort` を ORDER BY へ変換する。

    **一意な列を最後に足す。** ページングは OFFSET/LIMIT で行うため、
    並びが一意でないと 2 ページ目に同じ行が現れることがある。
    """
    allowed = set(resolver.sortable_columns())
    order: list[Any] = []

    for key in keys:
        if key.column not in allowed:
            raise ValidationError(
                f"{key.column} では並び替えできません。",
                details={
                    "field": "sort",
                    "column": key.column,
                    "sortable_columns": sorted(allowed),
                },
            )
        computed = _computed_sort_expression(resolver.info, key.column)
        if computed is not None:
            order.append(computed.desc() if key.descending else computed.asc())
            continue
        attribute = resolver.attribute(key.column)
        if attribute is None:
            raise ValidationError(
                f"{key.column} では並び替えできません。",
                details={"field": "sort", "column": key.column},
            )
        order.append(attribute.desc() if key.descending else attribute.asc())

    if not order:
        for name in resolver.info.default_sort:
            attribute = resolver.attribute(name)
            if attribute is not None:
                order.append(attribute.asc())

    # tie-break。既に一意列が入っている場合も重ねて害はない
    tie_break = getattr(resolver.info.model, resolver.info.pk_attr, None)
    if isinstance(tie_break, InstrumentedAttribute):
        order.append(tie_break.asc())

    return order


def build_statement(
    resolver: ColumnResolver,
    *,
    dataset_id: int,
    filters: tuple[FilterExpr, ...] = (),
    keyword: str | None = None,
    sort: tuple[SortKey, ...] = (),
    parent_pk: int | None = None,
) -> Select[Any]:
    """一覧の SELECT を組み立てる。

    `dataset_id` の条件を**必ず**入れる。Dataset をまたいで行が漏れると、
    別事業者のデータが混ざるという最悪の不具合になる（要件5）。
    """
    info = resolver.info
    model = info.model
    statement = select(model)

    if hasattr(model, "dataset_id"):
        # 自分で dataset_id を持つならそれで絞る。`calendar` /
        # `calendar_dates` は JOIN を減らすために意図的に冗長に持っている。
        statement = statement.where(model.dataset_id == dataset_id)
        if parent_pk is not None and info.parent_attr:
            statement = statement.where(getattr(model, info.parent_attr) == parent_pk)
    elif info.parent_attr and info.parent_table:
        # dataset_id を持たないテーブル（stop_times / shape_points）は
        # 親を JOIN して絞り込む。行数のため列を削っている（設計書 D-10）。
        from app.gtfs.tables import TABLES

        parent_info = TABLES[info.parent_table]
        parent_model = parent_info.model
        parent_pk_attr = getattr(parent_model, parent_info.pk_attr)
        statement = statement.join(
            parent_model, getattr(model, info.parent_attr) == parent_pk_attr
        ).where(parent_model.dataset_id == dataset_id)
        if parent_pk is not None:
            statement = statement.where(getattr(model, info.parent_attr) == parent_pk)
    else:
        raise ValidationError(
            f"{info.name} は Dataset で絞り込めません（登録簿の設定漏れ）。",
            details={"table": info.name},
        )

    conditions: list[ColumnElement[bool]] = [
        build_filter(resolver, expr, dataset_id=dataset_id) for expr in filters
    ]

    if keyword:
        keyword_condition = build_keyword_filter(resolver, keyword, dataset_id=dataset_id)
        if keyword_condition is not None:
            conditions.append(keyword_condition)

    if conditions:
        statement = statement.where(and_(*conditions))

    return statement.order_by(*build_sort(resolver, sort))


def apply_keyset(
    resolver: ColumnResolver, statement: Select[Any], after: int | None
) -> Select[Any]:
    """キーセットページング（API 設計 1-6）。

    `pk > after` で進む。OFFSET を使わないため、深いページでも一定の速度で
    返せる。巨大テーブルで `page=10000` を許すと OFFSET が線形に効いて
    実用にならない。

    1 ページ目と 2 ページ目以降で並び順が変わらないよう、キーセットを
    使う経路では最初から `pk ASC` に統一する。
    """
    pk_attr = getattr(resolver.info.model, resolver.info.pk_attr, None)
    if not isinstance(pk_attr, InstrumentedAttribute):
        raise ValidationError("このテーブルはカーソルページングに対応していません。")

    statement = statement.order_by(None).order_by(pk_attr.asc())
    if after is None:
        return statement
    return statement.where(pk_attr > after)


def serialize_value(value: Any, spec: FieldSpec | None) -> Any:
    """DB の値を API の表現へ変換する（API 設計 1-9）。

    GTFS 時刻は秒の整数で保持しているため、そのまま返すと利用者が読めない。
    `"25:30:00"` の文字列へ戻す。日付は `YYYYMMDD`。
    """
    if value is None:
        return None

    if spec is not None:
        if spec.type is FieldType.TIME and isinstance(value, int):
            from app.gtfs.gtfs_time import format_time

            return format_time(value)
        if spec.type is FieldType.DATE and isinstance(value, date):
            from app.gtfs.gtfs_time import format_date

            return format_date(value)

    if isinstance(value, Decimal):
        # **末尾のゼロを落とす。** 運賃は NUMERIC なので `200` が
        # `Decimal("200.0000")` になり、そのまま返すと画面に `200.0000` と出る。
        # 同値だが、原本と見比べる人には別物に見える（Export と同じ判断）
        return f"{value.normalize():f}"

    return value


__all__ = [
    "ColumnResolver",
    "allowed_op_names",
    "allowed_ops",
    "apply_keyset",
    "build_filter",
    "build_keyword_filter",
    "build_sort",
    "build_statement",
    "serialize_value",
]
