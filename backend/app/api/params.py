"""一覧 API のクエリ文字列を解釈する（API 設計 1-6）。

**ここは HTTP の文法だけを扱う。** SQL は組み立てない（それは
`app/repositories/list_query.py`）。値が spec のホワイトリストに載っているか
という判断もここでは行わない。

分けている理由は 2 つある。

  1. 文法エラー（`sort=` の空要素、`op` の綴り間違い）と、意味エラー
     （並び替えできない列を指定した）で返すべき情報が違う
  2. Repository を HTTP から独立させ、CLI や Export から同じ絞り込みを
     使えるようにする
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.errors import ValidationError

# 列フィルタとして解釈しないクエリパラメータ（API 設計 1-6）
RESERVED_PARAMS = frozenset(
    {
        "page",
        "page_size",
        "sort",
        "q",
        "fields",
        "after",
        "count",
        # 地図用
        "bbox",
        "zoom",
        "limit",
        # 期間指定（services の effective-dates）
        "from",
        "to",
        # 一部の一覧が持つ絞り込みの別名（明示的に受けるもの）
        "profile",
        "language",
        "table_name",
    }
)


class Op(StrEnum):
    """フィルタ演算子（API 設計 1-6）。"""

    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"
    CONTAINS = "contains"
    STARTS = "starts"
    ENDS = "ends"
    IN = "in"
    BETWEEN = "between"
    ISNULL = "isnull"


# 複数値を取る演算子
MULTI_VALUE_OPS = frozenset({Op.IN, Op.BETWEEN})


@dataclass(frozen=True, slots=True)
class SortKey:
    column: str
    descending: bool

    def __str__(self) -> str:
        return f"-{self.column}" if self.descending else self.column


@dataclass(frozen=True, slots=True)
class FilterExpr:
    column: str
    op: Op
    # `in` / `between` は複数、それ以外は 1 要素
    values: tuple[str, ...]


def parse_sort(raw: str | None) -> tuple[SortKey, ...]:
    """`sort=-stop_name,stop_id` を解釈する。

    ホワイトリスト照合は行わない（列名の妥当性は Repository が spec と照合する）。
    """
    if not raw or not raw.strip():
        return ()

    keys: list[SortKey] = []
    seen: set[str] = set()

    for part in raw.split(","):
        token = part.strip()
        if not token:
            raise ValidationError(
                "sort に空の要素があります。",
                details={"field": "sort", "value": raw},
            )

        descending = token.startswith("-")
        column = token[1:] if descending else token
        if not column:
            raise ValidationError(
                "sort の列名がありません。",
                details={"field": "sort", "value": raw},
            )

        # 同じ列を 2 回書くと SQL としては後ろが無意味になる。黙って無視すると
        # 「指定したのに効かない」になるため、はっきり拒否する。
        if column in seen:
            raise ValidationError(
                f"sort に同じ列が複数あります: {column}",
                details={"field": "sort", "column": column},
            )
        seen.add(column)
        keys.append(SortKey(column=column, descending=descending))

    return tuple(keys)


def parse_fields(raw: str | None) -> tuple[str, ...]:
    """`fields=pk,stop_id,stop_name` を解釈する。"""
    if not raw or not raw.strip():
        return ()

    names = [part.strip() for part in raw.split(",")]
    if any(not name for name in names):
        raise ValidationError(
            "fields に空の要素があります。",
            details={"field": "fields", "value": raw},
        )
    # 順序は保ちつつ重複を除く（列順は spec 由来なので影響しない）
    return tuple(dict.fromkeys(names))


def _split_values(raw: str) -> tuple[str, ...]:
    r"""カンマ区切りを分解する。`\,` はリテラルのカンマ（API 設計 1-6）。

    停留所名に読点ではなくカンマを使うフィードが実在するため、
    エスケープを用意しないと `in:` で指定できない値が生じる。
    """
    values: list[str] = []
    current: list[str] = []
    escaped = False

    for char in raw:
        if escaped:
            # `\,` 以外の `\x` は文字通りに残す（`\` を消さない）
            if char != ",":
                current.append("\\")
            current.append(char)
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == ",":
            values.append("".join(current))
            current = []
            continue
        current.append(char)

    if escaped:
        current.append("\\")
    values.append("".join(current))
    return tuple(values)


def parse_filter_value(column: str, raw: str) -> FilterExpr:
    """`contains:市役所` のような 1 件のフィルタを解釈する。

    `op` を省略した `?stop_id=23_1` は `eq` として扱う。省略を許すのは、
    URL を手で書くときと、UI が単純な等値検索を出すときの両方で楽になるため。
    """
    op_name, separator, value = raw.partition(":")

    if not separator:
        return FilterExpr(column=column, op=Op.EQ, values=(raw,))

    try:
        op = Op(op_name)
    except ValueError as exc:
        raise ValidationError(
            f"{column} のフィルタ演算子が不正です: {op_name}",
            details={
                "field": column,
                "op": op_name,
                "allowed_ops": sorted(item.value for item in Op),
            },
        ) from exc

    if op is Op.ISNULL:
        normalized = value.strip().lower()
        if normalized not in ("true", "false", "1", "0", ""):
            raise ValidationError(
                f"{column} の isnull には true / false を指定してください。",
                details={"field": column, "value": value},
            )
        # 値の省略（`?zone_id=isnull:`）は true とみなす
        return FilterExpr(
            column=column,
            op=op,
            values=("true" if normalized in ("true", "1", "") else "false",),
        )

    values = _split_values(value)

    if op in MULTI_VALUE_OPS:
        if op is Op.BETWEEN and len(values) != 2:
            raise ValidationError(
                f"{column} の between には値を 2 つ指定してください。",
                details={"field": column, "value": value},
            )
        if op is Op.IN and not any(values):
            raise ValidationError(
                f"{column} の in に値がありません。",
                details={"field": column},
            )
        return FilterExpr(column=column, op=op, values=values)

    if len(values) != 1:
        raise ValidationError(
            f"{column} の {op.value} には値を 1 つだけ指定してください。",
            details={"field": column, "value": value},
        )

    return FilterExpr(column=column, op=op, values=values)


def parse_filters(query_params: dict[str, str]) -> tuple[FilterExpr, ...]:
    """予約語以外のクエリパラメータを列フィルタとして解釈する。"""
    filters: list[FilterExpr] = []
    for key, value in query_params.items():
        if key in RESERVED_PARAMS:
            continue
        filters.append(parse_filter_value(key, value))
    return tuple(filters)


__all__ = [
    "MULTI_VALUE_OPS",
    "RESERVED_PARAMS",
    "FilterExpr",
    "Op",
    "SortKey",
    "parse_fields",
    "parse_filter_value",
    "parse_filters",
    "parse_sort",
]
