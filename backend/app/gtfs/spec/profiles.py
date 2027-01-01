"""Validation プロファイル（設計書 A-5-5）。

**GTFS-JP は国際標準の列を再定義しているのではなく、必須区分を厳しくして
いるだけである。** したがってプロファイルは差分だけを持つ。列定義を版ごとに
複製すると必ず乖離する（B-3）。

区分の出典は公共交通運行情報標準データ仕様（GTFS-JP）第 4.0 版の
「8.2 ファイルリスト」と「（参考3）GTFS Schedule 日本標準仕様書と
GTFS 国際標準仕様のファイル、フィールドの必須等区分の差分」。第3版の区分は
国交省「GTFS-JP v3 と GTFS Schedule 日本標準仕様書の差分」（令和8年3月）の
3.1・3.2 の表による。
"""

from __future__ import annotations

from app.gtfs.spec.definitions import ALL_FILES
from app.gtfs.spec.types import Profile, Requirement

REQ = Requirement.REQUIRED
COND = Requirement.CONDITIONALLY_REQUIRED
REC = Requirement.RECOMMENDED
OPT = Requirement.OPTIONAL
FORBID = Requirement.CONDITIONALLY_FORBIDDEN
NOT_NEEDED = Requirement.NOT_NEEDED

LEGACY_JP_FILES = frozenset({"agency_jp.txt", "office_jp.txt", "pattern_jp.txt", "routes_jp.txt"})

# -----------------------------------------------------------------------------
# ファイル区分の JP 差分（第4.0版 8.2 / 参考3(1)）
# -----------------------------------------------------------------------------
_JP4_FILE_OVERRIDES = {
    "feed_info.txt": REQ,  # 国際: 条件付必須
    "agency.txt": REQ,
    "stops.txt": REQ,  # 国際: 条件付必須
    "routes.txt": REQ,
    "trips.txt": REQ,
    "stop_times.txt": REQ,
    "calendar.txt": COND,
    "calendar_dates.txt": COND,
    # **国際標準では任意だが GTFS-JP では必須。**
    # 無償の交通サービスのみを含むデータセットでも設定する。
    "fare_attributes.txt": REQ,
    # 全線同額の均一運賃の場合以外は必須
    "fare_rules.txt": COND,
    # 読み仮名の設定が必須なため、ファイル自体も必須
    "translations.txt": REQ,
    # フリー乗降を設定したルート・便がある場合は必須
    "shapes.txt": COND,
    "attributions.txt": REC,
    "transfers.txt": REC,
    "frequencies.txt": OPT,
    "pathways.txt": OPT,
    # pathways にエレベーターがある場合は必須
    "levels.txt": COND,
}

# -----------------------------------------------------------------------------
# フィールド区分の JP 差分（第4.0版 参考3(2) の全29項目）
# -----------------------------------------------------------------------------
_JP4_FIELD_OVERRIDES = {
    # feed_info.txt
    ("feed_info.txt", "default_lang"): NOT_NEEDED,
    ("feed_info.txt", "feed_start_date"): REQ,
    ("feed_info.txt", "feed_end_date"): REQ,
    ("feed_info.txt", "feed_version"): REQ,
    ("feed_info.txt", "feed_contact_email"): REC,
    ("feed_info.txt", "feed_contact_url"): REC,
    # agency.txt
    ("agency.txt", "agency_id"): REQ,
    ("agency.txt", "agency_lang"): REQ,
    ("agency.txt", "agency_phone"): REC,
    ("agency.txt", "agency_fare_url"): REC,
    ("agency.txt", "agency_email"): REC,
    # stops.txt
    ("stops.txt", "stop_name"): REQ,
    # 読み仮名は translations.txt で表現するため不要
    ("stops.txt", "tts_stop_name"): NOT_NEEDED,
    ("stops.txt", "stop_lat"): REQ,
    ("stops.txt", "stop_lon"): REQ,
    # 運賃計算に使うため条件付必須
    ("stops.txt", "zone_id"): COND,
    ("stops.txt", "location_type"): REQ,
    ("stops.txt", "stop_timezone"): NOT_NEEDED,
    ("stops.txt", "platform_code"): REC,
    # routes.txt
    ("routes.txt", "agency_id"): REQ,
    ("routes.txt", "route_color"): REC,
    ("routes.txt", "route_text_color"): REC,
    # trips.txt
    ("trips.txt", "trip_headsign"): REC,
    ("trips.txt", "direction_id"): REC,
    # stop_times.txt
    ("stop_times.txt", "stop_headsign"): REC,
    ("stop_times.txt", "timepoint"): REC,
    # attributions.txt
    ("attributions.txt", "is_producer"): COND,
    ("attributions.txt", "is_operator"): COND,
    ("attributions.txt", "is_authority"): COND,
}


GTFS_JP_4 = Profile(
    name="gtfs_jp_4",
    label="GTFS-JP 第4.0版（2026年3月）",
    file_overrides=_JP4_FILE_OVERRIDES,
    field_overrides=_JP4_FIELD_OVERRIDES,
    # 旧版の JP 拡張ファイルは第4.0版の対象外。ただし **Import では読める**
    # 必要があるため、レジストリからは除外せず「作成不要」として扱う。
    # 除外すると未知ファイル扱いになり、正規化テーブルへ入らなくなる。
    excluded_files=frozenset(),
)


# -----------------------------------------------------------------------------
# 第3版（標準的なバス情報フォーマット第3版、令和3年7月）の区分
#
# **第3版のデータを第4.0版の基準で検査しない。** 以前は第4.0版と同じ区分を
# 使っており、第3版では任意だった feed_info の期間・版や location_type が
# 無いだけで ERROR になっていた。第3版に無いファイル・列（attributions など）は
# 国際標準の区分のまま（基準＝ definitions.py）。
# -----------------------------------------------------------------------------
_JP3_FILE_OVERRIDES = {
    **_JP4_FILE_OVERRIDES,
    "shapes.txt": OPT,  # 第4.0版で 任意 → 条件付必須
    "transfers.txt": OPT,  # 第4.0版で 任意 → 推奨
    "attributions.txt": OPT,  # 第3版には無い（第4.0版で追加）
    "levels.txt": COND,  # 第3版には無い。国際標準の区分のまま
}

_JP3_FIELD_OVERRIDES = {
    # feed_info.txt（期間と版は第3版では任意）
    ("feed_info.txt", "feed_start_date"): OPT,
    ("feed_info.txt", "feed_end_date"): OPT,
    ("feed_info.txt", "feed_version"): OPT,
    # agency.txt
    ("agency.txt", "agency_id"): REQ,
    ("agency.txt", "agency_lang"): REQ,  # 固定値（ja）
    # stops.txt
    ("stops.txt", "stop_name"): REQ,
    ("stops.txt", "stop_lat"): REQ,
    ("stops.txt", "stop_lon"): REQ,
    ("stops.txt", "zone_id"): COND,
    ("stops.txt", "parent_station"): OPT,  # 第4.0版で 任意 → 条件付必須
    ("stops.txt", "stop_timezone"): NOT_NEEDED,
    ("stops.txt", "wheelchair_boarding"): NOT_NEEDED,  # 第4.0版で 不要 → 任意
    # routes.txt
    ("routes.txt", "agency_id"): REQ,
    # trips.txt
    ("trips.txt", "shape_id"): OPT,  # 第4.0版で 任意 → 条件付必須
    # stop_times.txt（第4.0版で Flex のため 必須 → 条件付必須）
    ("stop_times.txt", "arrival_time"): REQ,
    ("stop_times.txt", "departure_time"): REQ,
    ("stop_times.txt", "stop_id"): REQ,
    # fare_rules.txt
    ("fare_rules.txt", "contains_id"): NOT_NEEDED,  # 第4.0版で 不要 → 任意
    # transfers.txt（第4.0版で 必須 → 条件付必須）
    ("transfers.txt", "from_stop_id"): REQ,
    ("transfers.txt", "to_stop_id"): REQ,
}


GTFS_JP_3 = Profile(
    name="gtfs_jp_3",
    label="GTFS-JP 第3版（2021年7月）",
    file_overrides=_JP3_FILE_OVERRIDES,
    field_overrides=_JP3_FIELD_OVERRIDES,
    # 第3版では JP 拡張ファイル（agency_jp など）が正規の任意ファイルである
    excluded_files=frozenset(),
)


INTERNATIONAL = Profile(
    name="international",
    label="GTFS 国際標準",
    # 差分なし（definitions.py が国際標準を基準にしている）。
    # 旧版 JP 拡張ファイルは国際標準に存在しないため除外する。
    file_overrides={},
    field_overrides={},
    excluded_files=LEGACY_JP_FILES,
)


PROFILES: dict[str, Profile] = {
    GTFS_JP_4.name: GTFS_JP_4,
    GTFS_JP_3.name: GTFS_JP_3,
    INTERNATIONAL.name: INTERNATIONAL,
}

DEFAULT_PROFILE = GTFS_JP_4.name


def profile_for_version(gtfs_jp_version: str | None) -> str:
    """取り込み元の版から既定の Validation プロファイルを導く（設計書 A-5-6）。

    Dataset 単位の設定が主であり、これはその初期値を決めるだけである。
    """
    mapping = {
        "jp_1": GTFS_JP_3.name,
        "jp_2": GTFS_JP_3.name,
        "jp_3": GTFS_JP_3.name,
        "jp_4": GTFS_JP_4.name,
        "international": INTERNATIONAL.name,
    }
    return mapping.get(gtfs_jp_version or "", DEFAULT_PROFILE)


__all__ = [
    "ALL_FILES",
    "DEFAULT_PROFILE",
    "GTFS_JP_3",
    "GTFS_JP_4",
    "INTERNATIONAL",
    "LEGACY_JP_FILES",
    "PROFILES",
    "profile_for_version",
]
