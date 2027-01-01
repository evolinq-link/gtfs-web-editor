"""仕様メタデータの応答スキーマ（API 設計 6-10）。

**このエンドポイントが汎用テーブル UI を駆動する。** 列・型・ラベル・
必須区分・許可演算子をフロントに書き写すと `app/gtfs/spec` と必ず乖離するため、
サーバが返す（設計書 B-3）。

`requirement` はプロファイル依存である（同じ `location_type` が
`gtfs_jp_4` では必須、`international` では任意）。必須マークの表示は
サーバの値に従わせる。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class EnumValueRead(BaseModel):
    value: int | str
    label: str


class ColumnRead(BaseModel):
    name: str
    type: str
    requirement: str = Field(description="必須 / 条件付必須 / 推奨 / 任意 / 条件付禁止 / 不要")
    label: str
    description: str = ""

    editable: bool
    key_locked: bool = Field(
        default=False,
        description=(
            "**既にある行では差し替えられない列。** その表の pk が親の FK である"
            "場合（`calendar.service_id`）に立つ。作成時は指定が必要なので"
            "`editable` は true のまま — 画面は更新のときだけ入力欄を出さない"
        ),
    )
    sortable: bool
    filterable: bool
    filter_ops: list[str] = Field(
        default_factory=list,
        description="この列に使える演算子。UI の絞り込みメニューはこれから生成する",
    )

    # 参照列（FOREIGN_ID）
    references: str | None = Field(
        default=None, description="参照先のファイル名。この列は展開形で返る"
    )
    reference_table: str | None = Field(default=None, description="参照先のテーブル名")

    enum_values: list[EnumValueRead] = Field(default_factory=list)
    min_value: float | None = None
    max_value: float | None = None
    max_length: int | None = None

    jp_extension: bool = Field(
        default=False, description="GTFS-JP 独自の列。UI で標準列と区別して示す"
    )
    suggestions: list[str] = Field(
        default_factory=list,
        description=(
            "入力の候補。**値を制限しない**（`enum_values` と違い候補外も正当）。"
            "UI は候補付きの入力欄にする"
        ),
    )
    default_value: str | None = Field(
        default=None, description="新規作成時の初期値（agency_timezone なら Asia/Tokyo）"
    )


class ReadingFieldRead(BaseModel):
    field: str
    reading_requirement: str
    translation_requirement: str


class TableSpecRead(BaseModel):
    table: str
    gtfs_file: str | None = Field(
        default=None,
        description="対応する GTFS ファイル名。内部テーブル（services）では null",
    )
    virtual: bool = Field(
        default=False,
        description="GTFS ファイルに対応しない内部テーブルか（services / 設計書 D-7）",
    )
    resource: str = Field(description="API の URL に現れる名前")
    group: str = Field(
        default="other",
        description=(
            "画面のメニューで束ねる組（agency / stops / routes / schedule / fares / "
            "translations / legacy_jp）。**表示名は画面側が持つ**（多言語）"
        ),
    )
    tier: str
    file_requirement: str
    label: str
    description: str = ""

    editable: bool = Field(
        description="この版でこのテーブルを編集できるか（専用画面を持つ shape_points は false）"
    )
    single_row: bool = Field(
        default=False,
        description=(
            "Dataset に 1 行しか持てない表（`feed_info`）。**画面は表ではなく"
            "設定フォームにする** — 表で見せると 2 行目を作れてしまう"
        ),
    )
    menu_hidden: bool = Field(
        default=False,
        description=(
            "メニューに並べない表（`shape_points`）。**画面と API は残る** — "
            "`shapes` の行から 1 形状に絞って開く。絞らずに開くと全形状の点が"
            "並ぶだけで意味を持たず、書くこともできないため"
        ),
    )
    legacy_jp: bool = Field(
        default=False,
        description=(
            "GTFS-JP 旧版だけのファイルか（設計書 D-14）。**編集はできるが、"
            "第4.0版の Export には出ない。** 画面はその旨を添える"
        ),
    )
    primary_gtfs_id: str | None = None
    keyword_search_columns: list[str] = Field(
        default_factory=list, description="q の対象列。検索欄の説明に出す"
    )
    display_column: str | None = Field(
        default=None,
        description=(
            "人が読む名前の列（stops なら stop_name）。**参照を選ばせる UI が "
            "「T1 / 中央病院」のような表示を作るために使う。** ID だけでは"
            "どの便かを選べない"
        ),
    )
    display_is_name: bool = Field(
        default=True,
        description=(
            "`display_column` がその行を言い表す名前か。false の場合は"
            "**GTFS ID を主に表示する**（`trips.trip_headsign` は行先の表示で"
            "あって便の名前ではなく、同じ路線の全便が同じ値になる）"
        ),
    )

    # 巨大テーブルはキーセットページング必須（API 設計 6-4）
    keyset_only: bool = False
    has_geometry: bool = False
    default_sort: list[str] = Field(default_factory=list)

    columns: list[ColumnRead]
    reading_fields: list[ReadingFieldRead] = Field(default_factory=list)


class ProfileRead(BaseModel):
    name: str
    label: str
    file_count: int


class ProfileListResponse(BaseModel):
    profiles: list[ProfileRead]
    default_profile: str


class TableSpecListResponse(BaseModel):
    profile: str
    tables: list[TableSpecRead]


__all__ = [
    "ColumnRead",
    "EnumValueRead",
    "ProfileListResponse",
    "ProfileRead",
    "ReadingFieldRead",
    "TableSpecListResponse",
    "TableSpecRead",
]
