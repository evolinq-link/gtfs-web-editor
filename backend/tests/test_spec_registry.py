"""GTFS 仕様レジストリのテスト。

このレジストリは Parser / Writer / Validator / API スキーマの唯一の真実である。
ここが間違っていると、間違いがそのまま全機能へ伝播する。DB を必要としない
純粋なデータ構造なので、厚くテストする価値が高い。
"""

from __future__ import annotations

import pytest

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.values import ValueParser
from app.gtfs.spec import (
    ALL_FILES,
    IMPORT_ORDER,
    LEGACY_JP_FILES,
    PROFILES,
    REQUIREMENT_SEVERITY,
    FieldType,
    Requirement,
    Severity,
    Tier,
    available_profiles,
    get_spec,
    profile_for_version,
)
from app.gtfs.spec.definitions import CEMV_SUPPORT_VALUES


# -----------------------------------------------------------------------------
# 構造の健全性
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("profile", ["international", "gtfs_jp_4"])
@pytest.mark.parametrize("filename", ["agency.txt", "routes.txt"])
def test_cemv_support_has_the_same_enum_for_editing_and_import(profile: str, filename: str) -> None:
    file_spec = get_spec(profile).get_file(filename)
    assert file_spec is not None
    column = file_spec.field_map()["cemv_support"]
    assert column.requirement is Requirement.OPTIONAL
    assert [(option.value, option.label) for option in column.enum_values] == [
        (0, "情報なし"),
        (1, "可"),
        (2, "不可"),
    ]
    assert {0, 1, 2} == CEMV_SUPPORT_VALUES


@pytest.mark.parametrize(
    ("raw", "expected", "has_error"),
    [("0", 0, False), ("1", 1, False), ("2", 2, False), (None, None, False), ("3", None, True)],
)
def test_cemv_support_parser_preserves_information_states(
    raw: str | None, expected: int | None, has_error: bool
) -> None:
    collector = IssueCollector(max_per_code=10)
    parser = ValueParser("routes.txt", collector)
    assert parser.enum(raw, "cemv_support", CEMV_SUPPORT_VALUES) == expected
    assert bool(collector.issues) is has_error


def test_all_profiles_load() -> None:
    for name in PROFILES:
        spec = get_spec(name)
        assert spec.profile == name
        assert spec.files


def test_unknown_profile_is_rejected() -> None:
    with pytest.raises(ValueError, match="未知のプロファイル"):
        get_spec("gtfs_jp_9")


def test_filenames_are_unique() -> None:
    names = [f.filename for f in ALL_FILES]
    assert len(names) == len(set(names))


def test_table_names_are_unique() -> None:
    tables = [f.table for f in ALL_FILES if f.table is not None]
    assert len(tables) == len(set(tables))


def test_field_names_are_unique_within_file() -> None:
    for spec in ALL_FILES:
        names = [f.name for f in spec.fields]
        assert len(names) == len(set(names)), f"{spec.filename} に重複した列がある"


def test_every_file_has_fields() -> None:
    for spec in ALL_FILES:
        assert spec.fields, f"{spec.filename} に列定義が無い"


def test_foreign_id_fields_reference_known_files() -> None:
    """FOREIGN_ID の参照先が実在するファイルであること。

    参照先の綴り間違いは、Import の参照解決が黙って失敗する形で現れる。
    """
    known = {f.filename for f in ALL_FILES}
    for spec in ALL_FILES:
        for field in spec.fields:
            if field.type is not FieldType.FOREIGN_ID:
                continue
            assert field.references is not None, (
                f"{spec.filename}.{field.name} は FOREIGN_ID だが references が無い"
            )
            assert field.references in known, (
                f"{spec.filename}.{field.name} の参照先 {field.references} が未定義"
            )


def test_import_order_covers_all_files() -> None:
    assert set(IMPORT_ORDER) == {f.filename for f in ALL_FILES}


def test_import_order_places_parents_first() -> None:
    """参照される側が先に処理されること（設計書 G-1 の依存順）。

    子を先に読むと参照解決ができない。calendar_dates → calendar のように
    「同じ service_id を指す」関係は例外として許す。
    """
    position = {name: index for index, name in enumerate(IMPORT_ORDER)}
    # 自己参照と、services を共有する calendar/calendar_dates は対象外
    exempt = {("calendar_dates.txt", "calendar.txt")}

    for spec in ALL_FILES:
        for field in spec.fields:
            if field.type is not FieldType.FOREIGN_ID or field.references is None:
                continue
            if field.references == spec.filename:
                continue  # 自己参照（stops.parent_station）
            if (spec.filename, field.references) in exempt:
                continue
            assert position[field.references] < position[spec.filename], (
                f"{spec.filename} が {field.references} より先に処理される"
                f"（{field.name} の解決ができない）"
            )


# -----------------------------------------------------------------------------
# GTFS-JP の必須区分（設計書 A-5-5）
# -----------------------------------------------------------------------------
def test_jp4_requires_files_that_international_does_not() -> None:
    """GTFS-JP で必須になるファイル。

    国際標準基準で検証すると見逃す項目であり、GTFS-JP 対応の核心である。
    """
    jp4 = get_spec("gtfs_jp_4")
    intl = get_spec("international")

    for filename in ("fare_attributes.txt", "translations.txt"):
        assert jp4.get_file(filename).requirement is Requirement.REQUIRED, filename
        assert intl.get_file(filename).requirement is Requirement.OPTIONAL, filename


def test_jp4_conditionally_requires_fare_rules_and_shapes() -> None:
    jp4 = get_spec("gtfs_jp_4")

    assert jp4.get_file("fare_rules.txt").requirement is Requirement.CONDITIONALLY_REQUIRED
    assert jp4.get_file("shapes.txt").requirement is Requirement.CONDITIONALLY_REQUIRED


@pytest.mark.parametrize(
    ("filename", "field_name", "expected"),
    [
        # 参考3(2) の全29項目から代表を検証する
        ("feed_info.txt", "default_lang", Requirement.NOT_NEEDED),
        ("feed_info.txt", "feed_start_date", Requirement.REQUIRED),
        ("feed_info.txt", "feed_version", Requirement.REQUIRED),
        ("agency.txt", "agency_id", Requirement.REQUIRED),
        ("agency.txt", "agency_lang", Requirement.REQUIRED),
        ("stops.txt", "stop_name", Requirement.REQUIRED),
        ("stops.txt", "tts_stop_name", Requirement.NOT_NEEDED),
        ("stops.txt", "stop_lat", Requirement.REQUIRED),
        ("stops.txt", "zone_id", Requirement.CONDITIONALLY_REQUIRED),
        ("stops.txt", "location_type", Requirement.REQUIRED),
        ("stops.txt", "stop_timezone", Requirement.NOT_NEEDED),
        ("stops.txt", "platform_code", Requirement.RECOMMENDED),
        ("routes.txt", "agency_id", Requirement.REQUIRED),
        ("routes.txt", "route_color", Requirement.RECOMMENDED),
        ("trips.txt", "trip_headsign", Requirement.RECOMMENDED),
        ("trips.txt", "direction_id", Requirement.RECOMMENDED),
        ("stop_times.txt", "stop_headsign", Requirement.RECOMMENDED),
        ("stop_times.txt", "timepoint", Requirement.RECOMMENDED),
        ("attributions.txt", "is_producer", Requirement.CONDITIONALLY_REQUIRED),
    ],
)
def test_jp4_field_requirements(filename: str, field_name: str, expected: Requirement) -> None:
    spec = get_spec("gtfs_jp_4").get_file(filename)
    assert spec is not None
    assert spec.field_map()[field_name].requirement is expected


def test_international_profile_has_no_jp_tightening() -> None:
    """国際標準プロファイルでは JP の厳しい区分が適用されないこと。

    国際標準のフィードを扱うときに JP 固有の ERROR で埋もれないようにする
    （設計書 A-5-5）。
    """
    intl = get_spec("international")

    assert intl.get_file("stops.txt").field_map()["location_type"].requirement is (
        Requirement.OPTIONAL
    )
    assert intl.get_file("agency.txt").field_map()["agency_lang"].requirement is (
        Requirement.OPTIONAL
    )


def test_international_profile_excludes_legacy_jp_files() -> None:
    intl = get_spec("international")
    assert not (intl.known_filenames() & LEGACY_JP_FILES)


def test_jp_profiles_include_legacy_files_for_import() -> None:
    """旧版 JP ファイルはレジストリから除外しない。

    除外すると未知ファイル扱いになり、正規化テーブルへ入らなくなる。
    第4.0版では「作成不要」だが「読めなくてよい」わけではない（要件51-4）。
    """
    for profile in ("gtfs_jp_4", "gtfs_jp_3"):
        assert get_spec(profile).known_filenames() >= LEGACY_JP_FILES, profile


def test_profile_application_does_not_mutate_base_definitions() -> None:
    """プロファイル適用が基底定義を書き換えないこと。

    書き換えていると、一度 JP プロファイルを読んだ後に international を
    読むと JP の区分が残る、という再現しにくい不具合になる。
    """
    base = {f.filename: f.requirement for f in ALL_FILES}

    get_spec("gtfs_jp_4")
    get_spec("international")

    after = {f.filename: f.requirement for f in ALL_FILES}
    assert base == after


# -----------------------------------------------------------------------------
# 読み仮名（設計書 A-5-4）
# -----------------------------------------------------------------------------
def test_stop_name_reading_is_required() -> None:
    """停留所名の読み仮名（ja-Hrkt）は GTFS-JP で必須。"""
    stops = get_spec("gtfs_jp_4").get_file("stops.txt")
    assert stops is not None

    readings = {r.field: r for r in stops.reading_fields}
    assert readings["stop_name"].reading_requirement is Requirement.REQUIRED


def test_other_reading_fields_are_recommended() -> None:
    spec = get_spec("gtfs_jp_4")
    for filename in ("agency.txt", "routes.txt", "trips.txt"):
        file_spec = spec.get_file(filename)
        assert file_spec is not None
        for reading in file_spec.reading_fields:
            assert reading.reading_requirement is Requirement.RECOMMENDED


# -----------------------------------------------------------------------------
# 区分 → Severity
# -----------------------------------------------------------------------------
def test_requirement_severity_mapping_is_complete() -> None:
    for requirement in Requirement:
        assert requirement in REQUIREMENT_SEVERITY


def test_required_violations_are_errors() -> None:
    assert REQUIREMENT_SEVERITY[Requirement.REQUIRED] is Severity.ERROR
    assert REQUIREMENT_SEVERITY[Requirement.CONDITIONALLY_REQUIRED] is Severity.ERROR
    assert REQUIREMENT_SEVERITY[Requirement.CONDITIONALLY_FORBIDDEN] is Severity.ERROR


def test_recommended_violations_are_warnings() -> None:
    assert REQUIREMENT_SEVERITY[Requirement.RECOMMENDED] is Severity.WARNING


def test_not_needed_is_info() -> None:
    """「不要」なのに設定されている場合は INFO。破棄はしない（要件6）。"""
    assert REQUIREMENT_SEVERITY[Requirement.NOT_NEEDED] is Severity.INFO


def test_optional_produces_no_finding() -> None:
    assert REQUIREMENT_SEVERITY[Requirement.OPTIONAL] is None


# -----------------------------------------------------------------------------
# Tier とプロファイル選択
# -----------------------------------------------------------------------------
def test_core_files_are_tier_a() -> None:
    spec = get_spec("gtfs_jp_4")
    for filename in (
        "agency.txt",
        "stops.txt",
        "routes.txt",
        "trips.txt",
        "stop_times.txt",
        "calendar.txt",
        "shapes.txt",
        "translations.txt",
    ):
        assert spec.get_file(filename).tier is Tier.A, filename


def test_pathways_are_tier_b() -> None:
    spec = get_spec("gtfs_jp_4")
    assert spec.get_file("pathways.txt").tier is Tier.B
    assert spec.get_file("levels.txt").tier is Tier.B


def test_legacy_jp_files_are_tier_c() -> None:
    spec = get_spec("gtfs_jp_3")
    for filename in sorted(LEGACY_JP_FILES):
        assert spec.get_file(filename).tier is Tier.C, filename
        assert spec.get_file(filename).legacy_jp is True, filename


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("jp_1", "gtfs_jp_3"),
        ("jp_2", "gtfs_jp_3"),
        ("jp_3", "gtfs_jp_3"),
        ("jp_4", "gtfs_jp_4"),
        ("international", "international"),
        ("unknown", "gtfs_jp_4"),
        (None, "gtfs_jp_4"),
    ],
)
def test_profile_for_version(version: str | None, expected: str) -> None:
    assert profile_for_version(version) == expected


def test_available_profiles_have_labels() -> None:
    profiles = available_profiles()
    assert len(profiles) == 3
    for name, label in profiles:
        assert name in PROFILES
        assert label


# -----------------------------------------------------------------------------
# 一覧 API のホワイトリスト（API 設計 1-6）
# -----------------------------------------------------------------------------
def test_sortable_and_filterable_columns_are_subsets_of_fields() -> None:
    """ホワイトリストが実在する列だけを含むこと。

    存在しない列名が混ざると、ORDER BY で 500 になる。
    """
    for spec in get_spec("gtfs_jp_4").files:
        names = set(spec.field_names())
        assert spec.sortable_columns() <= names, spec.filename
        assert spec.filterable_columns() <= names, spec.filename


def test_keyword_search_columns_exist() -> None:
    for spec in get_spec("gtfs_jp_4").files:
        names = set(spec.field_names())
        for column in spec.keyword_search_columns:
            assert column in names, f"{spec.filename} の検索対象 {column} が未定義"


def test_every_table_offers_keyword_search() -> None:
    """全テーブルで同じ検索 UI を出す。

    検索対象が空のテーブルだけ検索欄が消えると、画面ごとに操作が変わって
    見える。テーブルごとに意味のある検索列を必ず 1 つ以上は持たせる。
    """
    for spec in get_spec("gtfs_jp_4").files:
        assert spec.keyword_search_columns, f"{spec.filename} に検索対象が無い"


def test_reading_fields_exist() -> None:
    for spec in get_spec("gtfs_jp_4").files:
        names = set(spec.field_names())
        for reading in spec.reading_fields:
            assert reading.field in names, (
                f"{spec.filename} の読み仮名対象 {reading.field} が未定義"
            )


def test_primary_gtfs_id_exists() -> None:
    for spec in get_spec("gtfs_jp_4").files:
        if spec.primary_gtfs_id is None:
            continue
        assert spec.primary_gtfs_id in set(spec.field_names()), spec.filename


def test_direction_id_follows_gtfs_jp_meaning() -> None:
    """GTFS-JP 第4.0版 trips.txt: direction_id は 0 = 復路、1 = 往路 [JP]。

    以前は逆（0 = 往路）に表示しており、画面で「往路」を選ぶと仕様とは逆の値が
    保存されていた。
    """
    trips = get_spec("gtfs_jp_4").get_file("trips.txt")
    assert trips is not None
    labels = {item.value: item.label for item in trips.field_map()["direction_id"].enum_values}
    assert labels == {0: "復路", 1: "往路"}


def test_jp_office_id_is_a_legacy_column() -> None:
    """trips.jp_office_id は第4.0版で本文から外れた（参考1）。出力では第3版でだけ書く。"""
    trips = get_spec("gtfs_jp_4").get_file("trips.txt")
    assert trips is not None
    assert trips.field_map()["jp_office_id"].legacy_jp
    assert not trips.field_map()["jp_pattern_id"].legacy_jp


def test_jp3_profile_follows_the_v3_categories() -> None:
    """第3版の区分（国交省「GTFS-JP v3 と日本標準仕様書の差分」3.1・3.2）。"""
    v3 = get_spec("gtfs_jp_3")
    v4 = get_spec("gtfs_jp_4")

    def req(spec: object, filename: str, field: str | None = None) -> Requirement:
        file_spec = spec.get_file(filename)  # type: ignore[attr-defined]
        assert file_spec is not None
        return file_spec.requirement if field is None else file_spec.field_map()[field].requirement

    # ファイル: 第4.0版で格上げされたもの
    assert req(v3, "shapes.txt") is Requirement.OPTIONAL
    assert req(v4, "shapes.txt") is Requirement.CONDITIONALLY_REQUIRED
    assert req(v3, "transfers.txt") is Requirement.OPTIONAL
    assert req(v3, "attributions.txt") is Requirement.OPTIONAL
    assert req(v3, "translations.txt") is Requirement.REQUIRED  # 第3版から必須
    # 列: 第4.0版で必須になったものは第3版では任意
    for filename, field in (
        ("feed_info.txt", "feed_start_date"),
        ("feed_info.txt", "feed_version"),
        ("stops.txt", "location_type"),
        ("stops.txt", "parent_station"),
        ("trips.txt", "shape_id"),
    ):
        assert req(v3, filename, field) is Requirement.OPTIONAL, (filename, field)
    # 列: 第4.0版で緩んだものは第3版では必須
    for filename, field in (
        ("stop_times.txt", "arrival_time"),
        ("stop_times.txt", "stop_id"),
        ("transfers.txt", "from_stop_id"),
    ):
        assert req(v3, filename, field) is Requirement.REQUIRED, (filename, field)
    assert req(v3, "stops.txt", "wheelchair_boarding") is Requirement.NOT_NEEDED
    assert req(v3, "fare_rules.txt", "contains_id") is Requirement.NOT_NEEDED


def test_schedule_extensions_registered_for_international() -> None:
    spec = get_spec("international")
    stops = spec.get_file("stops.txt")
    trips = spec.get_file("trips.txt")
    licenses = spec.get_file("licenses.txt")
    assert stops is not None and trips is not None and licenses is not None
    assert {entry.value for entry in stops.field_map()["stop_access"].enum_values} == {0, 1}
    assert {"safe_duration_factor", "safe_duration_offset"} <= set(trips.field_names())
    assert licenses.field_names() == (
        "licensed_table_name",
        "license_spdx_id",
        "custom_license_url",
    )
