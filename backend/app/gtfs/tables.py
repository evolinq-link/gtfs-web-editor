"""閲覧・編集 API が扱うテーブルの登録簿（API 設計 6-1）。

**列の定義は持たない。** 列・型・ラベル・必須区分・並び替え可否は
`app/gtfs/spec` が唯一の真実である（設計書 B-3）。ここが持つのは
spec には書けない「DB 側の事実」だけである。

  - どの SQLAlchemy モデルか
  - `dataset_id` を自分で持つか、親テーブル経由で辿るか
  - 参照（`*_pk`）の展開に使う表示列
  - ジオメトリを持つか

この 2 つを分けておかないと、UI が表を描くための情報と Parser が CSV を
読むための情報が混ざり、どちらかを変えたときに他方が壊れる。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.gtfs.spec.types import (
    EnumValue,
    FieldSpec,
    FieldType,
    FileSpec,
    Requirement,
    Tier,
)
from app.models.gtfs.core import (
    Agency,
    Calendar,
    CalendarDate,
    Route,
    Service,
    Shape,
    ShapePoint,
    Stop,
    StopTime,
    Trip,
)
from app.models.gtfs.jp import JpAgencyInfo, JpOffice, JpPattern, JpRouteInfo
from app.models.gtfs.optional import (
    Attribution,
    FareAttribute,
    FareRule,
    FeedInfo,
    Frequency,
    Level,
    License,
    Pathway,
    Transfer,
    Translation,
)


@dataclass(frozen=True, slots=True)
class Reference:
    """`*_pk` 列の展開方法。

    一覧に `parent_station_pk: 400` だけを返すと、名前を出すために行ごとの
    追加リクエストが必要になる（API 設計 6-1 の N+1 の議論）。参照先の
    「pk・GTFS ID・表示名」の最小セットを埋め込むため、その 3 列を宣言する。
    """

    # spec 上の列名（例: parent_station）
    field: str
    # モデルの属性名（例: parent_station_pk）
    attr: str
    # 参照先のテーブル名（この登録簿のキー）
    table: str
    # 未解決参照の退避列（設計書 D-1 原則2）。None なら退避列を持たない
    raw_attr: str | None = None


@dataclass(frozen=True, slots=True)
class TableInfo:
    """1 テーブルの DB 側の事実。"""

    name: str
    model: type[Any]
    # URL に現れる名前（API 設計 1-2。ハイフン区切り）
    resource: str

    # 画面のメニューで束ねる組（UI 設計 1-3）。
    #
    # **23 テーブルを平らに並べると探せない。** 役割で束ねる。組の名前は
    # 識別子にとどめ、表示名は画面側（多言語）が持つ。ここに置くのは、
    # テーブルが増えたときに画面のリストを直し忘れないようにするためである。
    group: str = "other"

    # GTFS ファイルに対応しないテーブルの列定義（`services` のみ / 設計書 D-7）。
    # spec レジストリは「GTFS のファイル」を表すものなので、ファイルが存在しない
    # 内部テーブルをそこへ混ぜると Import / Export / Validation が
    # 実在しないファイルを扱うことになる。DB 側の事実としてここに置く。
    virtual_spec: FileSpec | None = None

    # 自分で dataset_id を持たないテーブルは、親を辿って絞り込む。
    # `stop_times` と `shape_points` は行数のため dataset_id を持たない（設計書 D-10）。
    parent_attr: str | None = None
    parent_table: str | None = None

    # 表示名に使う列（参照展開の第 3 要素）
    display_attr: str | None = None
    # `display_attr` がその行を**言い表す名前**か。
    #
    # 参照列をどう表示するかに使う。`stops.stop_name`（富山駅前）は名前だが、
    # `trips.trip_headsign`（富山駅前）は**行先の表示であって便の名前ではない**。
    # 同じ路線の全便が同じ値を持つため、これを主に出すとどの便か分からない。
    # False のテーブルは GTFS ID を主に出し、表示名は補助として添える。
    display_is_name: bool = True

    # 汎用の表（行編集）で書き換えてよいか。
    #
    # False にするのは、**行だけを書き換えると派生データと矛盾する**
    # テーブルである。`shape_points` は `shapes.geom` /
    # `geom_simplified` / `total_distance_m` の元であり、1 点だけ直しても
    # それらは追従しない（地図が古い線を描いたまま `geom_stale` も立たない）。
    # 点列は Shape Editor（`PUT /shapes/{pk}/points`）で扱う。そこは保存の
    # たびに派生データを作り直す。
    row_editable: bool = True

    # **Dataset に 1 行しか持てない表。**
    #
    # `feed_info.txt` は GTFS の仕様で 1 レコードである。表（行の一覧）で
    # 見せると「+ 新規」で 2 行目を作れてしまい、2 つのうちどちらが効くのか
    # という問いを利用者に作らせる。画面は設定フォームにし、ここでは
    # 2 行目の作成を断る根拠として持つ。
    single_row: bool = False

    # **メニューに並べない表。**
    #
    # `shape_points` は書けない（`row_editable=False`）うえ、形状で絞らずに
    # 開くと全形状の点が延々と並ぶだけで意味を持たない。メニューに置くと、
    # 来た人を毎回 shapes へ案内するだけの項目になる。画面と API は残し、
    # **`shapes` の行から「点を見る」で 1 形状に絞って**開く。
    menu_hidden: bool = False

    # GTFS ID 列のモデル属性名
    gtfs_id_attr: str | None = None

    references: tuple[Reference, ...] = ()

    # 楽観ロックの version を自分で持つか（stop_times は親 Trip の version を使う）
    has_version: bool = True
    # PostGIS のジオメトリ列
    geometry_attr: str | None = None
    # 既定の並び順（安定したページングのため必ず一意になる列を最後に置く）
    default_sort: tuple[str, ...] = ("pk",)
    # 一覧の既定ページサイズを超える巨大テーブル。キーセットページング必須
    keyset_only: bool = False
    # 主キーの属性名。単行取得に使う
    pk_attr: str = "pk"
    # 追加で常に返す列（spec に無いが UI が必要とするもの）
    extra_read_attrs: tuple[str, ...] = ()

    def dataset_filter_path(self) -> list[str]:
        """dataset_id へ到達するための親の連鎖。"""
        if self.parent_table is None:
            return []
        return [self.parent_table]


# `services` は GTFS に対応するファイルが無い内部テーブルである（設計書 D-7）。
# GTFS には service_id の実体を定義するファイルが無く、calendar.txt と
# calendar_dates.txt の和集合として存在する。閲覧 API と汎用テーブル UI が
# 必要とするため、列定義だけをここに持つ。
_SERVICES_SPEC = FileSpec(
    filename="services",
    table="services",
    label_en="Service IDs",
    tier=Tier.A,
    requirement=Requirement.CONDITIONALLY_REQUIRED,
    label="運行日 ID",
    description=(
        "便を「どの日に走るか」でまとめる名前（GTFS の service_id）。"
        "trips の各便がこの ID を 1 つ持ち、中身は「運行日（曜日）」と"
        "「運行日の例外」で決める（例: 平日 / 土日祝）。"
        "GTFS に services.txt は無く、この表は 2 つのファイルに現れる ID の"
        "受け皿である。曜日と例外日は行から運行日エディタを開いて編集する。"
    ),
    fields=(
        FieldSpec(
            "service_id",
            FieldType.ID,
            Requirement.REQUIRED,
            "運行日 ID",
            description="便（trips）が指す名前。日付そのものではない（例: 平日、土日祝）",
            # 自由入力は可のまま、よく使う9区分を候補として出す（値は制限しない）。
            suggestions=(
                "全日",
                "平日（月～金）",
                "平日（月～土）",
                "土曜",
                "日曜",
                "祝日",
                "日曜・祝日",
                "土曜・日曜",
                "土曜・日曜・祝日",
            ),
        ),
        FieldSpec(
            "source",
            FieldType.ENUM,
            Requirement.REQUIRED,
            "定義元",
            description="calendar.txt と calendar_dates.txt のどちらに現れたか",
            editable=False,
            enum_values=(
                EnumValue("calendar", "calendar.txt のみ"),
                EnumValue("calendar_dates", "calendar_dates.txt のみ"),
                EnumValue("both", "両方"),
            ),
        ),
    ),
    primary_gtfs_id="service_id",
    keyword_search_columns=("service_id",),
)


# `shapes` も内部テーブルである。GTFS の shapes.txt は点の列挙しか持たず、
# shape_id の実体を定義するファイルが無い（設計書 D-8）。点列は shape_points、
# ID と表示用キャッシュは shapes に分けて保持する。
_SHAPES_SPEC = FileSpec(
    filename="shapes",
    table="shapes",
    label_en="Shapes",
    tier=Tier.A,
    requirement=Requirement.OPTIONAL,
    label="経路形状",
    description=(
        "便が通る道の線（GTFS の shape_id）。shapes.txt は点の列挙しか持たず、"
        "ID の実体を定義するファイルが無いため、ID と集計値をこの表に、"
        "点列を別の表（経路形状の点）に分けて持つ。線の編集は行から Shape Editor で行う。"
    ),
    fields=(
        FieldSpec("shape_id", FieldType.ID, Requirement.REQUIRED, "形状 ID"),
        # 以下は shape_points から導出する値。編集対象ではない。
        FieldSpec(
            "point_count",
            FieldType.INTEGER,
            Requirement.OPTIONAL,
            "点数",
            editable=False,
        ),
        FieldSpec(
            "total_distance_m",
            FieldType.FLOAT,
            Requirement.OPTIONAL,
            "距離（m）",
            editable=False,
        ),
        FieldSpec(
            "dist_unit",
            FieldType.TEXT,
            Requirement.OPTIONAL,
            "距離の単位",
            description="元フィードの shape_dist_traveled の単位推定（設計書 H-4）。",
            editable=False,
        ),
        FieldSpec(
            "geom_stale",
            FieldType.ENUM,
            Requirement.OPTIONAL,
            "形状キャッシュ再生成待ち",
            editable=False,
            filterable=True,
            enum_values=(EnumValue("false", "最新"), EnumValue("true", "再生成待ち")),
        ),
        # 以下は trips / routes からの集計。**形状 ID だけでは何の経路か
        # 分からない**ため、代表の路線名と使用便数を添える（UI 設計 6-1）。
        # 集計値なので絞り込みは提供しない（1 ページ分をまとめて引く実装であり、
        # 全件に対する WHERE は別の仕組みが必要になる）。並び替えだけは
        # 相関サブクエリで対応する（`list_query.py::_computed_sort_expression`）。
        FieldSpec(
            "route_label",
            FieldType.TEXT,
            Requirement.OPTIONAL,
            "利用路線",
            description="この形状を使う便の路線。複数ある場合は代表 1 件と件数。",
            editable=False,
            sortable=True,
            filterable=False,
        ),
        FieldSpec(
            "trip_count",
            FieldType.INTEGER,
            Requirement.OPTIONAL,
            "使用便数",
            description="この形状を使う便の数。上書き保存の影響範囲になる（要件20）。",
            editable=False,
            sortable=False,
            filterable=False,
        ),
    ),
    primary_gtfs_id="shape_id",
    keyword_search_columns=("shape_id",),
)


_TABLES: tuple[TableInfo, ...] = (
    TableInfo(
        name="agency",
        group="agency",
        model=Agency,
        resource="agency",
        display_attr="agency_name",
        gtfs_id_attr="agency_id",
        default_sort=("agency_id", "pk"),
    ),
    TableInfo(
        name="stops",
        group="stops",
        model=Stop,
        resource="stops",
        display_attr="stop_name",
        gtfs_id_attr="stop_id",
        references=(
            Reference("parent_station", "parent_station_pk", "stops", "raw_parent_station"),
            Reference("level_id", "level_pk", "levels", "raw_level_id"),
        ),
        geometry_attr="geom",
        default_sort=("stop_id", "pk"),
    ),
    TableInfo(
        name="routes",
        group="routes",
        model=Route,
        resource="routes",
        display_attr="route_long_name",
        gtfs_id_attr="route_id",
        references=(Reference("agency_id", "agency_pk", "agency", "raw_agency_id"),),
        default_sort=("route_id", "pk"),
    ),
    TableInfo(
        name="services",
        group="schedule",
        model=Service,
        resource="services",
        virtual_spec=_SERVICES_SPEC,
        display_attr="service_id",
        gtfs_id_attr="service_id",
        default_sort=("service_id", "pk"),
    ),
    TableInfo(
        name="calendar",
        group="schedule",
        model=Calendar,
        resource="calendar",
        parent_attr="service_pk",
        parent_table="services",
        pk_attr="service_pk",
        # `calendar` は `services` と 1:0..1 で、自分の version 列を持たない
        # （`services` と違って GtfsBase を継承しない）。親（Service）の version
        # で守る（`calendar_dates` / `stop_times` と同じ形）。これが抜けていると
        # 汎用の表編集が「自分の version 列」を探しに行って見つからず、
        # 常に版数不一致（実際には誰も編集していないのに 409）になる。
        has_version=False,
        default_sort=("service_pk",),
    ),
    TableInfo(
        name="calendar_dates",
        group="schedule",
        model=CalendarDate,
        resource="calendar-dates",
        parent_attr="service_pk",
        parent_table="services",
        has_version=False,
        default_sort=("service_pk", "date"),
    ),
    TableInfo(
        name="shapes",
        group="routes",
        model=Shape,
        resource="shapes",
        virtual_spec=_SHAPES_SPEC,
        display_attr="shape_id",
        gtfs_id_attr="shape_id",
        geometry_attr="geom",
        default_sort=("shape_id", "pk"),
    ),
    TableInfo(
        name="shape_points",
        group="routes",
        # 点列は Shape Editor だけが書き換える（派生データを作り直すため）
        row_editable=False,
        # メニューには出さない。shapes の行から 1 形状に絞って開く
        menu_hidden=True,
        model=ShapePoint,
        resource="shape-points",
        parent_attr="shape_pk",
        parent_table="shapes",
        has_version=False,
        default_sort=("shape_pk", "shape_pt_sequence"),
        keyset_only=True,
    ),
    TableInfo(
        name="trips",
        group="schedule",
        model=Trip,
        resource="trips",
        display_attr="trip_headsign",
        # 行先表示は便の名前ではない（同じ路線の全便が同じ値になる）
        display_is_name=False,
        gtfs_id_attr="trip_id",
        references=(
            Reference("route_id", "route_pk", "routes", "raw_route_id"),
            Reference("service_id", "service_pk", "services", "raw_service_id"),
            Reference("shape_id", "shape_pk", "shapes", "raw_shape_id"),
            # 第3版までの office_jp.txt への参照。第4.0版では廃止され、ID だけが
            # 残る（マスタ行が無いのが正常）。したがって `*_pk` が NULL でも
            # 「壊れた参照」ではない。退避列を別に持たず ID 列そのものを指す。
            #
            # **jp_pattern_id は参照にしない。** 第4.0版では pattern_jp.txt が
            # 廃止され、trips.txt の文字列が正になる（モデルの注記を参照）。参照に
            # すると画面は jp_patterns から選ぶ欄を出し、マスタの無い第4.0版の
            # データでは値を入力できない（受入条件 A-4）。マスタとの紐付け
            # （`jp_pattern_pk`）は書き込み時に ID から付け直す
            # （`gtfs_write_service._link_jp_pattern`）。
            Reference("jp_office_id", "jp_office_pk", "jp_offices", "jp_office_id"),
        ),
        default_sort=("trip_id", "pk"),
    ),
    TableInfo(
        name="stop_times",
        group="schedule",
        model=StopTime,
        resource="stop-times",
        parent_attr="trip_pk",
        parent_table="trips",
        has_version=False,
        references=(Reference("stop_id", "stop_pk", "stops", "raw_stop_id"),),
        default_sort=("trip_pk", "stop_sequence"),
        # **数百万行。全件取得の API を作らないための宣言**（要件36）
        keyset_only=True,
    ),
    TableInfo(
        name="feed_info",
        group="agency",
        single_row=True,
        model=FeedInfo,
        resource="feed-info",
        display_attr="feed_publisher_name",
        default_sort=("pk",),
    ),
    TableInfo(
        name="frequencies",
        group="schedule",
        model=Frequency,
        resource="frequencies",
        references=(Reference("trip_id", "trip_pk", "trips", "raw_trip_id"),),
        default_sort=("trip_pk", "start_time"),
    ),
    TableInfo(
        name="transfers",
        group="schedule",
        model=Transfer,
        resource="transfers",
        references=(
            Reference("from_stop_id", "from_stop_pk", "stops", "raw_from_stop_id"),
            Reference("to_stop_id", "to_stop_pk", "stops", "raw_to_stop_id"),
            Reference("from_route_id", "from_route_pk", "routes", "raw_from_route_id"),
            Reference("to_route_id", "to_route_pk", "routes", "raw_to_route_id"),
            Reference("from_trip_id", "from_trip_pk", "trips", "raw_from_trip_id"),
            Reference("to_trip_id", "to_trip_pk", "trips", "raw_to_trip_id"),
        ),
        default_sort=("pk",),
    ),
    TableInfo(
        name="fare_attributes",
        group="fares",
        model=FareAttribute,
        resource="fare-attributes",
        display_attr="fare_id",
        gtfs_id_attr="fare_id",
        references=(Reference("agency_id", "agency_pk", "agency", "raw_agency_id"),),
        default_sort=("fare_id", "pk"),
    ),
    TableInfo(
        name="fare_rules",
        group="fares",
        model=FareRule,
        resource="fare-rules",
        references=(
            Reference("fare_id", "fare_pk", "fare_attributes", "raw_fare_id"),
            Reference("route_id", "route_pk", "routes", "raw_route_id"),
        ),
        default_sort=("pk",),
    ),
    TableInfo(
        name="licenses",
        group="agency",
        model=License,
        resource="licenses",
        default_sort=("licensed_table_name", "pk"),
    ),
    TableInfo(
        name="translations",
        group="translations",
        model=Translation,
        resource="translations",
        default_sort=("table_name", "field_name", "language", "pk"),
    ),
    TableInfo(
        name="attributions",
        group="agency",
        model=Attribution,
        resource="attributions",
        display_attr="organization_name",
        gtfs_id_attr="attribution_id",
        references=(
            Reference("agency_id", "agency_pk", "agency", "raw_agency_id"),
            Reference("route_id", "route_pk", "routes", "raw_route_id"),
            Reference("trip_id", "trip_pk", "trips", "raw_trip_id"),
        ),
        default_sort=("pk",),
    ),
    TableInfo(
        name="levels",
        group="stops",
        model=Level,
        resource="levels",
        display_attr="level_name",
        gtfs_id_attr="level_id",
        default_sort=("level_id", "pk"),
    ),
    TableInfo(
        name="pathways",
        group="stops",
        model=Pathway,
        resource="pathways",
        gtfs_id_attr="pathway_id",
        references=(
            Reference("from_stop_id", "from_stop_pk", "stops", "raw_from_stop_id"),
            Reference("to_stop_id", "to_stop_pk", "stops", "raw_to_stop_id"),
        ),
        default_sort=("pathway_id", "pk"),
    ),
    # --- GTFS-JP 旧版拡張（Tier C / 設計書 D-14）-------------------------------
    TableInfo(
        name="jp_agency_info",
        group="legacy_jp",
        model=JpAgencyInfo,
        resource="jp/agency-info",
        parent_attr="agency_pk",
        parent_table="agency",
        pk_attr="agency_pk",
        default_sort=("agency_pk",),
    ),
    TableInfo(
        name="jp_route_info",
        group="legacy_jp",
        model=JpRouteInfo,
        resource="jp/route-info",
        parent_attr="route_pk",
        parent_table="routes",
        pk_attr="route_pk",
        default_sort=("route_pk",),
    ),
    TableInfo(
        name="jp_offices",
        group="legacy_jp",
        model=JpOffice,
        resource="jp/offices",
        display_attr="office_name",
        gtfs_id_attr="office_id",
        default_sort=("office_id", "pk"),
    ),
    TableInfo(
        name="jp_patterns",
        group="legacy_jp",
        model=JpPattern,
        resource="jp/patterns",
        display_attr="jp_pattern_id",
        gtfs_id_attr="jp_pattern_id",
        default_sort=("jp_pattern_id", "pk"),
    ),
)

TABLES: dict[str, TableInfo] = {info.name: info for info in _TABLES}

# URL の resource 名 → テーブル名。ルータはこちらで引く。
RESOURCES: dict[str, TableInfo] = {info.resource: info for info in _TABLES}


def get_table(name: str) -> TableInfo | None:
    """テーブル名で引く。resource 名（ハイフン区切り）も受ける。"""
    info = TABLES.get(name)
    if info is not None:
        return info
    return RESOURCES.get(name)


def parent_reference(info: TableInfo) -> Reference | None:
    """親テーブルを指す**暗黙の参照**（`stop_times.trip_id` → `trips`）。

    `dataset_id` を持たない従属テーブル（`stop_times` / `shape_points` /
    `calendar` / `calendar_dates`）は親を `parent_attr` で指しており、
    `references` には載っていない。しかし GTFS 上は `trip_id` という
    **参照列**であり、利用者から見れば `route_id` と同じ扱いである。

    載せないままだと 2 つの不具合が起きる。

      1. 一覧が `trip_id: 15355`（内部 pk）を GTFS の ID として返す
      2. `trip_id=eq:T1` が「bigint = varchar」で 500 になる

    **`references` に直接足さない理由**は、削除ポリシー
    （`repositories/references.py`）が親子関係を `parent_attr` から別に
    数えているためである。両方に入れると「stop_times が 2 回参照している」
    ことになり、削除ダイアログの件数が二重になる。

    未解決参照（`raw_*`）を持たないのは、親が無い子行は存在できないためである
    （FK が NOT NULL）。
    """
    if info.parent_attr is None or info.parent_table is None:
        return None
    target = TABLES.get(info.parent_table)
    if target is None or target.gtfs_id_attr is None:
        return None
    return Reference(
        field=target.gtfs_id_attr,
        attr=info.parent_attr,
        table=info.parent_table,
        raw_attr=None,
    )


def all_references(info: TableInfo) -> tuple[Reference, ...]:
    """展開・絞り込みで参照として扱う列（登録簿 + 親テーブル）。

    **表示と絞り込みはこれを使う。** 削除ポリシーは `info.references` と
    `parent_attr` を別々に見る（`parent_reference` の注記）。
    """
    parent = parent_reference(info)
    return info.references if parent is None else (*info.references, parent)


# 旧版 JP 拡張のリソース名の接頭辞（API 設計 6-9）。URL を `jp/` で分けるのは、
# 「これは旧版の拡張である」ことをアドレスに出しておくためである。
JP_PREFIX = "jp/"

# 一覧 API を公開するリソース。ここに無いものは URL として存在しない。
LISTABLE_RESOURCES: tuple[str, ...] = tuple(
    info.resource for info in _TABLES if not info.resource.startswith(JP_PREFIX)
)

JP_RESOURCES: tuple[str, ...] = tuple(
    info.resource for info in _TABLES if info.resource.startswith(JP_PREFIX)
)

# `jp/` を除いた名前。ルータが 2 セグメント目として受け取る値。
JP_RESOURCE_NAMES: tuple[str, ...] = tuple(
    resource.removeprefix(JP_PREFIX) for resource in JP_RESOURCES
)


class GtfsResource(StrEnum):
    """URL のリソース名（API 設計 1-2）。

    **これを path パラメータの型にする。** 文字列で受けると
    `/api/datasets/1/summary` のような既存の下位パスと衝突しうるし、
    未知の名前が Service 層まで届く。列挙で受ければ FastAPI が
    ルーティング段階で弾き、OpenAPI にも候補が載る。

    値は `_TABLES` の `resource` と一致させる（`test_tables_registry` が検査する）。
    """

    AGENCY = "agency"
    STOPS = "stops"
    ROUTES = "routes"
    SERVICES = "services"
    CALENDAR = "calendar"
    CALENDAR_DATES = "calendar-dates"
    SHAPES = "shapes"
    SHAPE_POINTS = "shape-points"
    TRIPS = "trips"
    STOP_TIMES = "stop-times"
    FEED_INFO = "feed-info"
    FREQUENCIES = "frequencies"
    TRANSFERS = "transfers"
    FARE_ATTRIBUTES = "fare-attributes"
    FARE_RULES = "fare-rules"
    LICENSES = "licenses"
    TRANSLATIONS = "translations"
    ATTRIBUTIONS = "attributions"
    LEVELS = "levels"
    PATHWAYS = "pathways"


__all__ = [
    "JP_PREFIX",
    "JP_RESOURCES",
    "JP_RESOURCE_NAMES",
    "LISTABLE_RESOURCES",
    "RESOURCES",
    "TABLES",
    "GtfsResource",
    "Reference",
    "TableInfo",
    "all_references",
    "get_table",
    "parent_reference",
]
