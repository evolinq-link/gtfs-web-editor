"""GTFS 仕様レジストリの型定義。

このレジストリが Parser / Writer / Validator / Export の列順 / API スキーマの
**唯一の真実**になる（設計書 B-3）。仕様変更時の修正箇所を 1 箇所に閉じる。

プロファイル（`gtfs_jp_4` / `gtfs_jp_3` / `international`）は
**同じ列定義に対して必須区分だけを差し替える**構造にしている。GTFS-JP は
国際標準の列を再定義しているのではなく区分を厳しくしているだけなので、
列定義を版ごとに複製すると必ず乖離する。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum


class Requirement(StrEnum):
    """必須区分（GTFS-JP 第4.0版 7章の定義）。

    値を日本語にしているのは、そのまま UI へ出せるようにするためである
    （`/api/spec/tables` の応答と画面の必須マークが同じ語になる）。
    """

    REQUIRED = "必須"
    CONDITIONALLY_REQUIRED = "条件付必須"
    RECOMMENDED = "推奨"
    OPTIONAL = "任意"
    CONDITIONALLY_FORBIDDEN = "条件付禁止"
    # 国際標準では定義されているが、国内データセットでは作成する必要がない
    NOT_NEEDED = "不要"


class Severity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


# 区分 → 違反時の Severity（設計書 A-5-5）
REQUIREMENT_SEVERITY: dict[Requirement, Severity | None] = {
    Requirement.REQUIRED: Severity.ERROR,
    Requirement.CONDITIONALLY_REQUIRED: Severity.ERROR,
    Requirement.RECOMMENDED: Severity.WARNING,
    Requirement.CONDITIONALLY_FORBIDDEN: Severity.ERROR,
    # 存在していれば INFO（「不要なのに設定されている」）
    Requirement.NOT_NEEDED: Severity.INFO,
    Requirement.OPTIONAL: None,
}


class FieldType(StrEnum):
    """列の型。Parser の変換規則と UI の入力方法を決める。"""

    TEXT = "text"
    # GTFS の ID。Dataset 内で一意
    ID = "id"
    # 他ファイルの ID を指す
    FOREIGN_ID = "foreign_id"
    INTEGER = "integer"
    FLOAT = "float"
    # 0/1/2 のような列挙。`enum_values` に候補を持つ
    ENUM = "enum"
    # YYYYMMDD
    DATE = "date"
    # HH:MM:SS。24 時間超を許す。内部は秒の整数
    TIME = "time"
    LATITUDE = "latitude"
    LONGITUDE = "longitude"
    # 6 桁の 16 進（先頭 # なし）
    COLOR = "color"
    URL = "url"
    EMAIL = "email"
    PHONE = "phone"
    # ISO 4217
    CURRENCY_CODE = "currency_code"
    CURRENCY_AMOUNT = "currency_amount"
    LANGUAGE = "language"
    TIMEZONE = "timezone"


class Tier(StrEnum):
    """対応の深さ（設計書 A-5-1）。"""

    # 正規化テーブル + 型付きカラム + GUI 編集
    A = "A"
    # 正規化テーブル + 閲覧
    B = "B"
    # 正規化テーブル（薄い型付け）。編集なし
    C = "C"
    # 原本ファイルをそのまま保持。正規化しない
    D = "D"


@dataclass(frozen=True, slots=True)
class EnumValue:
    value: int | str
    label: str
    # 英語 UI 用。**無ければ値そのものを出す**（`3` より `Bus` が分かるが、
    # 訳の無い列挙で日本語を英語 UI に混ぜるより値のほうが混乱しない）
    label_en: str | None = None


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """1 列の定義。"""

    name: str
    type: FieldType
    requirement: Requirement
    label: str
    description: str = ""

    # モデルの属性名。CSV の列名と異なる場合に指定する
    # （例: `parent_station` → `parent_station_pk` / `raw_parent_station`）
    model_attr: str | None = None
    # FOREIGN_ID のとき、参照先のファイル名
    references: str | None = None

    enum_values: tuple[EnumValue, ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    max_length: int | None = None

    # 一覧 API で並び替え・絞り込みを許すか（API 設計 1-6 のホワイトリスト）
    sortable: bool = True
    filterable: bool = True
    editable: bool = True

    # GTFS-JP の拡張フィールドか（UI で標準列と視覚的に区別する）
    jp_extension: bool = False
    # 第4.0版で本文から外れた旧版の拡張列（参考1。`FileSpec.legacy_jp` の列版）。
    # 第4.0版で出力するときは書かない（参照先の office_jp.txt も書かないため）
    legacy_jp: bool = False

    # 入力の候補。**値を制限しない**（`enum_values` との違いはここ）。
    # タイムゾーンのように「実際に使う値はほぼ 1 つだが、仕様上は IANA の
    # 全ゾーンが正当」という列のために持つ。UI は候補付きの入力欄にする。
    suggestions: tuple[str, ...] = ()
    # 新規作成時の初期値。空欄から始めると毎回同じ値を打つことになる列に置く。
    default_value: str | None = None
    # 英語 UI 用の表示名。**無ければ列名（`stop_name`）を出す。**
    # GTFS の識別子はもともと英語なので、訳が無いときは識別子のほうが読める
    label_en: str | None = None
    # 他の表から集計して見せるだけの列（GTFS のファイルには存在しない）。
    #
    # **Export に書かない。** 画面が「その運賃はどの路線に効くのか」を出すために
    # spec へ載せるが、CSV へ書くと仕様に無い列を吐くことになる（要件28）。
    derived: bool = False

    @property
    def is_id(self) -> bool:
        return self.type in (FieldType.ID, FieldType.FOREIGN_ID)


@dataclass(frozen=True, slots=True)
class ReadingField:
    """読み仮名・翻訳の対象（設計書 A-5-4）。"""

    field: str
    # ja-Hrkt の要求度。停留所名は必須、それ以外は推奨
    reading_requirement: Requirement
    translation_requirement: Requirement = Requirement.RECOMMENDED


@dataclass(frozen=True, slots=True)
class FileSpec:
    """1 ファイルの定義。"""

    filename: str
    # 対応する DB テーブル名。Tier D では None
    table: str | None
    tier: Tier
    requirement: Requirement
    label: str
    fields: tuple[FieldSpec, ...]

    # このファイルの主たる GTFS ID 列
    primary_gtfs_id: str | None = None
    # 横断キーワード検索（`q`）の対象列
    keyword_search_columns: tuple[str, ...] = ()
    # 読み仮名・翻訳の対象列
    reading_fields: tuple[ReadingField, ...] = ()
    # GTFS-JP 旧版のみのファイル（第4.0版では出力しない）
    legacy_jp: bool = False
    description: str = ""
    # 英語 UI 用の表示名。**無ければファイル名（`stops.txt`）を出す。**
    # GTFS の識別子はもともと英語なので、訳が無いときは識別子のほうが読める
    label_en: str | None = None

    def field_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.fields}

    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)

    def sortable_columns(self) -> frozenset[str]:
        return frozenset(f.name for f in self.fields if f.sortable)

    def filterable_columns(self) -> frozenset[str]:
        return frozenset(f.name for f in self.fields if f.filterable)

    def required_fields(self) -> tuple[FieldSpec, ...]:
        return tuple(f for f in self.fields if f.requirement is Requirement.REQUIRED)


@dataclass(frozen=True, slots=True)
class GtfsSpec:
    """あるプロファイルにおける仕様全体。"""

    profile: str
    label: str
    files: tuple[FileSpec, ...]

    def file_map(self) -> dict[str, FileSpec]:
        return {f.filename: f for f in self.files}

    def get_file(self, filename: str) -> FileSpec | None:
        return self.file_map().get(filename)

    def get_table(self, table: str) -> FileSpec | None:
        for spec in self.files:
            if spec.table == table:
                return spec
        return None

    def required_files(self) -> tuple[FileSpec, ...]:
        return tuple(f for f in self.files if f.requirement is Requirement.REQUIRED)

    def known_filenames(self) -> frozenset[str]:
        return frozenset(f.filename for f in self.files)


# -----------------------------------------------------------------------------
# プロファイル適用
# -----------------------------------------------------------------------------
FileOverrides = dict[str, Requirement]
FieldOverrides = dict[tuple[str, str], Requirement]


@dataclass(frozen=True, slots=True)
class Profile:
    """必須区分の差分だけを持つプロファイル定義。"""

    name: str
    label: str
    file_overrides: FileOverrides = field(default_factory=dict)
    field_overrides: FieldOverrides = field(default_factory=dict)
    # このプロファイルで扱わないファイル（旧版専用など）
    excluded_files: frozenset[str] = frozenset()


def apply_profile(files: tuple[FileSpec, ...], profile: Profile) -> GtfsSpec:
    """基底の列定義へプロファイルの区分差分を適用する。

    列定義そのものは複製せず、`requirement` のみ差し替える。
    """
    applied: list[FileSpec] = []

    for spec in files:
        if spec.filename in profile.excluded_files:
            continue

        file_requirement = profile.file_overrides.get(spec.filename, spec.requirement)

        new_fields = tuple(
            replace(
                f,
                requirement=profile.field_overrides.get((spec.filename, f.name), f.requirement),
            )
            for f in spec.fields
        )

        applied.append(replace(spec, requirement=file_requirement, fields=new_fields))

    return GtfsSpec(profile=profile.name, label=profile.label, files=tuple(applied))
