"""ファイル → テーブルの積み込み計画。

`gtfs/spec` は「GTFS としてどういう列があるか」を持つ。ここは「それを DB の
どの列へどう入れるか」を持つ。両者を分けているのは、GTFS 仕様の知識と
DB スキーマの知識が別の理由で変わるためである。

**設計書 G-1 からの変更（記録）**

設計書は staging テーブル（全列 TEXT）へ COPY し、`INSERT ... SELECT` で
参照解決する 2 フェーズ方式を採っていた。実装では
**「Python 側で解決して最終テーブルへ直接 COPY する」**方式に変える。

staging を採る理由として設計書が挙げていたのは 3 点で、いずれも代替できる。

  1. 「COPY は制約違反で全体が失敗する」
     → 不正行を Python 側で先に弾けば COPY は失敗しない。行単位の除外と
        指摘の記録が、SQL より素直に書ける。
  2. 「参照解決を SQL の集合演算で一括実行できる」
     → 親の `(gtfs_id → pk)` を dict に持てば、100 万行の解決でも 1 秒以内。
        親テーブルは Dataset 内で数千〜数万件なのでメモリも問題にならない。
  3. 「壊れたフィードも読み取り専用で確認できる」
     → FK を NULL にして `raw_*_id` へ退避する処理は、どちらの方式でも同じ。

得られるもの: 21 テーブル分の動的 SQL 生成（数百行）が不要になり、
1 リクエストあたりのテーブル作成／破棄も無くなる。失うものは無い。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.gtfs.spec import FileSpec

# 値の変換関数。CSV の文字列（None を含む）を DB へ入れる値にする。
Converter = Callable[[str | None], Any]


@dataclass(frozen=True, slots=True)
class ForeignRef:
    """参照解決の指示。

    `csv_field` の値を `parent` の ID マップで引き、見つかれば `pk_column` に
    pk を入れる。見つからなければ `raw_column` に元の文字列を残し、
    未解決として記録する（設計書 D-1 原則2）。
    """

    csv_field: str
    parent: str
    pk_column: str
    raw_column: str | None
    # 必須参照か。未解決時に ERROR にするか WARNING にするかを分ける
    required: bool = True


@dataclass(frozen=True, slots=True)
class ColumnMapping:
    """CSV の 1 列 → DB の 1 列。"""

    csv_field: str
    db_column: str
    convert: Converter
    # 値が無いときに使う既定値（DB 側に server_default があるものは None のまま）
    default: Any = None


@dataclass(slots=True)
class TablePlan:
    """1 テーブルへの積み込み計画。"""

    # 対象テーブル
    table: str
    # 由来する GTFS ファイル
    filename: str
    # このテーブルの GTFS ID 列（Dataset 内で一意）。ID マップの登録に使う
    id_field: str | None
    # dataset_id 列を持つか（stop_times / shape_points は持たない）
    has_dataset_id: bool = True
    # extra_fields 列を持つか
    has_extra_fields: bool = True
    # 監査列（created_at 等）を DB 既定値に任せるか
    columns: list[ColumnMapping] = field(default_factory=list)
    refs: list[ForeignRef] = field(default_factory=list)
    # このテーブルを ID マップとして登録する名前（子から参照される）
    provides: str | None = None

    def db_columns(self) -> list[str]:
        """COPY に渡す列名（順序が COPY の値順と一致する）。"""
        names: list[str] = []
        if self.has_dataset_id:
            names.append("dataset_id")
        names.extend(mapping.db_column for mapping in self.columns)
        for ref in self.refs:
            names.append(ref.pk_column)
            if ref.raw_column:
                names.append(ref.raw_column)
        if self.has_extra_fields:
            names.append("extra_fields")
        return names


def spec_columns_for(
    spec: FileSpec,
    *,
    exclude: frozenset[str] = frozenset(),
    converters: dict[str, Converter] | None = None,
    default_converter: Converter = lambda value: value,
) -> list[ColumnMapping]:
    """FileSpec から素直な 1:1 の列対応を作る。

    `model_attr` が指定されている列（参照列）は `ForeignRef` で扱うため、
    ここでは除外する。
    """
    converters = converters or {}
    mappings: list[ColumnMapping] = []

    for field_spec in spec.fields:
        if field_spec.name in exclude:
            continue
        # 参照列は ForeignRef が担当する
        if field_spec.model_attr is not None and field_spec.model_attr.endswith("_pk"):
            continue

        mappings.append(
            ColumnMapping(
                csv_field=field_spec.name,
                db_column=field_spec.model_attr or field_spec.name,
                convert=converters.get(field_spec.name, default_converter),
            )
        )

    return mappings
