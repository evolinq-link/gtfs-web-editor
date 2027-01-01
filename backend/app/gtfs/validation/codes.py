"""Validation のエラーコード。

設計書 A-5-5 の JP 固有ルールと、GTFS 共通のルールをここで一元管理する。
Job の `error_code`・API 応答・UI の対応表がすべてこの値で紐づく。
"""

from __future__ import annotations

from enum import StrEnum


class Code(StrEnum):
    # --- ファイル・列の構造 ---------------------------------------------------
    MISSING_REQUIRED_FILE = "MISSING_REQUIRED_FILE"
    MISSING_CONDITIONAL_FILE = "MISSING_CONDITIONAL_FILE"
    MISSING_RECOMMENDED_FILE = "MISSING_RECOMMENDED_FILE"
    PROHIBITED_FILE = "PROHIBITED_FILE"
    EMPTY_FILE = "EMPTY_FILE"
    MISSING_REQUIRED_COLUMN = "MISSING_REQUIRED_COLUMN"
    MISSING_RECOMMENDED_COLUMN = "MISSING_RECOMMENDED_COLUMN"
    DUPLICATE_COLUMN = "DUPLICATE_COLUMN"
    UNKNOWN_COLUMN = "UNKNOWN_COLUMN"
    UNKNOWN_FILE = "UNKNOWN_FILE"
    MALFORMED_ROW = "MALFORMED_ROW"
    NON_UTF8_ENCODING = "NON_UTF8_ENCODING"

    # --- 値 -------------------------------------------------------------------
    MISSING_REQUIRED_VALUE = "MISSING_REQUIRED_VALUE"
    MISSING_RECOMMENDED_VALUE = "MISSING_RECOMMENDED_VALUE"
    UNNECESSARY_VALUE = "UNNECESSARY_VALUE"
    INVALID_INTEGER = "INVALID_INTEGER"
    INVALID_NUMBER = "INVALID_NUMBER"
    INVALID_LATITUDE = "INVALID_LATITUDE"
    INVALID_LONGITUDE = "INVALID_LONGITUDE"
    INVALID_TIME = "INVALID_TIME"
    INVALID_DATE = "INVALID_DATE"
    INVALID_ENUM_VALUE = "INVALID_ENUM_VALUE"
    INVALID_COLOR = "INVALID_COLOR"
    INVALID_TIMEZONE = "INVALID_TIMEZONE"
    VALUE_TOO_LONG = "VALUE_TOO_LONG"

    # --- 一意性・参照 ---------------------------------------------------------
    DUPLICATE_ID = "DUPLICATE_ID"
    DUPLICATE_STOP_SEQUENCE = "DUPLICATE_STOP_SEQUENCE"
    DUPLICATE_SHAPE_PT_SEQUENCE = "DUPLICATE_SHAPE_PT_SEQUENCE"
    UNRESOLVED_AGENCY_ID = "UNRESOLVED_AGENCY_ID"
    UNRESOLVED_ROUTE_ID = "UNRESOLVED_ROUTE_ID"
    UNRESOLVED_SERVICE_ID = "UNRESOLVED_SERVICE_ID"
    UNRESOLVED_SHAPE_ID = "UNRESOLVED_SHAPE_ID"
    UNRESOLVED_STOP_ID = "UNRESOLVED_STOP_ID"
    UNRESOLVED_TRIP_ID = "UNRESOLVED_TRIP_ID"
    UNRESOLVED_PARENT_STATION = "UNRESOLVED_PARENT_STATION"
    UNRESOLVED_LEVEL_ID = "UNRESOLVED_LEVEL_ID"
    UNRESOLVED_FARE_ID = "UNRESOLVED_FARE_ID"
    UNRESOLVED_TRANSLATION_TARGET = "UNRESOLVED_TRANSLATION_TARGET"

    # --- 論理 -----------------------------------------------------------------
    SERVICE_WITHOUT_CALENDAR = "SERVICE_WITHOUT_CALENDAR"
    TRIP_WITHOUT_STOP_TIMES = "TRIP_WITHOUT_STOP_TIMES"
    TRIP_WITH_SINGLE_STOP_TIME = "TRIP_WITH_SINGLE_STOP_TIME"
    FEED_INFO_REQUIRED_FOR_TRANSLATIONS = "FEED_INFO_REQUIRED_FOR_TRANSLATIONS"
    FLEX_WINDOW_WITH_STOP_TIME = "FLEX_WINDOW_WITH_STOP_TIME"
    MISSING_TIMEPOINT_TIME = "MISSING_TIMEPOINT_TIME"
    TRANSFER_REQUIRED_FIELD = "TRANSFER_REQUIRED_FIELD"
    TRIP_SHAPE_REQUIRED_FOR_CONTINUOUS = "TRIP_SHAPE_REQUIRED_FOR_CONTINUOUS"
    LICENSE_DUPLICATE_TABLE = "LICENSE_DUPLICATE_TABLE"
    LICENSE_SOURCE_REQUIRED = "LICENSE_SOURCE_REQUIRED"
    STOP_ACCESS_FORBIDDEN = "STOP_ACCESS_FORBIDDEN"
    STOP_TIME_DECREASING = "STOP_TIME_DECREASING"
    ARRIVAL_AFTER_DEPARTURE = "ARRIVAL_AFTER_DEPARTURE"
    MISSING_FIRST_LAST_TIME = "MISSING_FIRST_LAST_TIME"
    STOP_WITHOUT_COORDINATES = "STOP_WITHOUT_COORDINATES"
    SHAPE_WITHOUT_POINTS = "SHAPE_WITHOUT_POINTS"
    FEED_INFO_MULTIPLE_ROWS = "FEED_INFO_MULTIPLE_ROWS"
    ROUTE_WITHOUT_NAME = "ROUTE_WITHOUT_NAME"

    # --- GTFS-JP 固有（設計書 A-5-5）-----------------------------------------
    JP_MISSING_STOP_NAME_READING = "JP_MISSING_STOP_NAME_READING"
    JP_MISSING_RECOMMENDED_READING = "JP_MISSING_RECOMMENDED_READING"
    JP_MISSING_ENGLISH_TRANSLATION = "JP_MISSING_ENGLISH_TRANSLATION"
    SHAPES_REQUIRED_FOR_CONTINUOUS = "SHAPES_REQUIRED_FOR_CONTINUOUS"
    NETWORKS_PROHIBITED = "NETWORKS_PROHIBITED"
    LEVELS_REQUIRED_FOR_ELEVATOR = "LEVELS_REQUIRED_FOR_ELEVATOR"
    JP_SHAPES_REQUIRED_FOR_CONTINUOUS = "JP_SHAPES_REQUIRED_FOR_CONTINUOUS"
    JP_NETWORKS_PROHIBITED = "JP_NETWORKS_PROHIBITED"
    JP_LEVELS_REQUIRED_FOR_ELEVATOR = "JP_LEVELS_REQUIRED_FOR_ELEVATOR"
    JP_FARE_RULES_REQUIRED = "JP_FARE_RULES_REQUIRED"
    JP_PARENT_ROUTE_ID_SEMANTICS = "JP_PARENT_ROUTE_ID_SEMANTICS"
    JP_DEPRECATED_EXTENSION_FILE = "JP_DEPRECATED_EXTENSION_FILE"
    JP_UNNECESSARY_FIELD = "JP_UNNECESSARY_FIELD"
    # 第4.0版の「値の設定方法」に書かれた規則（§9: 適合の条件に含まれる）
    JP_FIRST_LAST_TIME_MISMATCH = "JP_FIRST_LAST_TIME_MISMATCH"
    JP_ZONE_ID_REQUIRED = "JP_ZONE_ID_REQUIRED"
    JP_ZONE_ID_NOT_ALLOWED = "JP_ZONE_ID_NOT_ALLOWED"
    JP_PARENT_STATION_REQUIRED = "JP_PARENT_STATION_REQUIRED"
    JP_PARENT_STATION_NOT_ALLOWED = "JP_PARENT_STATION_NOT_ALLOWED"
    JP_ROUTE_TEXT_COLOR_PAIR = "JP_ROUTE_TEXT_COLOR_PAIR"
    JP_FIXED_VALUE = "JP_FIXED_VALUE"
    JP_LANGUAGE_NOT_JA = "JP_LANGUAGE_NOT_JA"
    JP_SHORT_FEED_PERIOD = "JP_SHORT_FEED_PERIOD"
    JP_LANGUAGE_CODE_CASE = "JP_LANGUAGE_CODE_CASE"

    # --- Tier D（原本保持のみ）------------------------------------------------
    FLEX_NOT_VALIDATED = "FLEX_NOT_VALIDATED"
    PASSTHROUGH_FILE_PRESENT = "PASSTHROUGH_FILE_PRESENT"


# 未解決参照のコードを参照先ファイルから引く
UNRESOLVED_CODE_BY_PARENT: dict[str, Code] = {
    "agency.txt": Code.UNRESOLVED_AGENCY_ID,
    "routes.txt": Code.UNRESOLVED_ROUTE_ID,
    "calendar.txt": Code.UNRESOLVED_SERVICE_ID,
    "shapes.txt": Code.UNRESOLVED_SHAPE_ID,
    "stops.txt": Code.UNRESOLVED_STOP_ID,
    "trips.txt": Code.UNRESOLVED_TRIP_ID,
    "levels.txt": Code.UNRESOLVED_LEVEL_ID,
    "fare_attributes.txt": Code.UNRESOLVED_FARE_ID,
}


# ルールの説明。`GET /api/datasets/{id}/validation/rules` が返す（API 設計 5-4）。
RULE_DESCRIPTIONS: dict[str, str] = {
    Code.MISSING_REQUIRED_FILE: "この仕様で必須のファイルが含まれていません。",
    Code.MISSING_CONDITIONAL_FILE: "条件を満たすため必須となるファイルがありません。",
    Code.MISSING_RECOMMENDED_FILE: "推奨されるファイルがありません。",
    Code.PROHIBITED_FILE: "この構成では作成してはならないファイルが含まれています。",
    Code.EMPTY_FILE: "ファイルにデータ行がありません。",
    Code.MISSING_REQUIRED_COLUMN: "必須の列がヘッダにありません。",
    Code.MISSING_RECOMMENDED_COLUMN: "推奨される列がヘッダにありません。",
    Code.DUPLICATE_COLUMN: "同じ列名が複数あります。",
    Code.UNKNOWN_COLUMN: "仕様に無い列です。値は保持し、出力時に元の位置へ戻します。",
    Code.UNKNOWN_FILE: "仕様に無いファイルです。原本のまま保持し、出力時に同梱します。",
    Code.MALFORMED_ROW: "列数がヘッダと一致しない行です。",
    Code.NON_UTF8_ENCODING: "UTF-8 以外の文字コードです。GTFS は UTF-8 を規定しています。",
    Code.MISSING_REQUIRED_VALUE: "必須の値が空です。",
    Code.MISSING_RECOMMENDED_VALUE: "推奨される値が空です。",
    Code.UNNECESSARY_VALUE: "この仕様では設定不要な値です。",
    Code.INVALID_TIME: "GTFS 時刻として解釈できません（24 時間超は正当です）。",
    Code.INVALID_DATE: "YYYYMMDD 形式の日付として解釈できません。",
    Code.VALUE_TOO_LONG: "値が列の最大文字数を超えています。",
    Code.INVALID_LATITUDE: "緯度が -90〜90 の範囲外です。",
    Code.INVALID_LONGITUDE: "経度が -180〜180 の範囲外です。",
    Code.DUPLICATE_ID: "同じ ID が Dataset 内に複数あります。",
    Code.DUPLICATE_STOP_SEQUENCE: "同じ便に同じ stop_sequence が複数あります。",
    Code.DUPLICATE_SHAPE_PT_SEQUENCE: "同じ形状に同じ shape_pt_sequence が複数あります。",
    Code.SERVICE_WITHOUT_CALENDAR: (
        "calendar.txt にも calendar_dates.txt にも定義が無い service_id です。"
    ),
    Code.TRIP_WITHOUT_STOP_TIMES: "停車時刻が 1 件も無い便です。",
    Code.TRIP_WITH_SINGLE_STOP_TIME: "停車時刻が 1 件しかない便です。",
    Code.FEED_INFO_REQUIRED_FOR_TRANSLATIONS: "翻訳がある場合は feed_info.txt が必須です。",
    Code.FLEX_WINDOW_WITH_STOP_TIME: "乗降時間帯と到着・出発時刻は併記できません。",
    Code.MISSING_TIMEPOINT_TIME: "確定時刻の行に到着・出発時刻が必要です。",
    Code.TRANSFER_REQUIRED_FIELD: "乗換種別に応じた必須項目が不足しています。",
    Code.TRIP_SHAPE_REQUIRED_FOR_CONTINUOUS: "フリー乗降を設定した便には形状 ID が必要です。",
    Code.LICENSE_DUPLICATE_TABLE: "同じ対象に複数のライセンス行があります。",
    Code.LICENSE_SOURCE_REQUIRED: "SPDX ID と独自 URL のいずれか一つを指定してください。",
    Code.STOP_ACCESS_FORBIDDEN: "停留所アクセスの設定と停留所種別・駅構内通路が矛盾しています。",
    Code.STOP_TIME_DECREASING: "停車順に対して時刻が逆行しています。",
    Code.ARRIVAL_AFTER_DEPARTURE: "到着時刻が出発時刻より後です。",
    Code.STOP_WITHOUT_COORDINATES: "座標が無い停留所です。地図に表示できません。",
    Code.SHAPE_WITHOUT_POINTS: "点が 1 つも無い形状です。",
    Code.FEED_INFO_MULTIPLE_ROWS: "feed_info.txt が複数行あります。",
    Code.ROUTE_WITHOUT_NAME: "route_short_name と route_long_name の両方が空です。",
    Code.JP_MISSING_STOP_NAME_READING: (
        "停留所名の読み仮名（ja-Hrkt）がありません。GTFS-JP では必須で、50 音検索に使われます。"
    ),
    Code.JP_MISSING_RECOMMENDED_READING: "読み仮名の設定が推奨されるフィールドです。",
    Code.JP_MISSING_ENGLISH_TRANSLATION: "英語（en）の翻訳が推奨されます。",
    Code.SHAPES_REQUIRED_FOR_CONTINUOUS: "フリー乗降を設定したフィードに形状ファイルが必要です。",
    Code.NETWORKS_PROHIBITED: "路線の network_id とネットワーク定義ファイルは併用できません。",
    Code.LEVELS_REQUIRED_FOR_ELEVATOR: "エレベーターを設定したフィードに階層ファイルが必要です。",
    Code.JP_SHAPES_REQUIRED_FOR_CONTINUOUS: (
        "フリー乗降が設定されたルート・便があるため shapes.txt が必須です。"
    ),
    Code.JP_NETWORKS_PROHIBITED: (
        "routes.txt に network_id があるため networks.txt / route_networks.txt は"
        "作成してはいけません。"
    ),
    Code.JP_LEVELS_REQUIRED_FOR_ELEVATOR: (
        "pathways.txt にエレベーターがあるため levels.txt が必須です。"
    ),
    Code.JP_FARE_RULES_REQUIRED: "均一運賃ではないため fare_rules.txt が必須です。",
    Code.JP_PARENT_ROUTE_ID_SEMANTICS: (
        "jp_parent_route_id の意味は第2版までと第3版以降で異なります。"
        "取り込み元の版を確認してください。値は変換していません。"
    ),
    Code.JP_DEPRECATED_EXTENSION_FILE: (
        "第4.0版では作成不要な JP 拡張ファイルです。読み込みは行っています。"
    ),
    Code.JP_UNNECESSARY_FIELD: (
        "GTFS-JP では設定不要なフィールドです。値は破棄せず保持しています。"
    ),
    Code.JP_FIRST_LAST_TIME_MISMATCH: (
        "便の最初と最後の停留所は、到着時刻と出発時刻の両方を同じ時刻で設定します。"
    ),
    Code.JP_ZONE_ID_REQUIRED: (
        "ゾーン制・距離制の運賃（fare_rules の origin_id 等）では、乗り場の zone_id が必須です。"
    ),
    Code.JP_ZONE_ID_NOT_ALLOWED: "乗り場（location_type 0）以外には zone_id を設定しません。",
    Code.JP_PARENT_STATION_REQUIRED: (
        "出入口・通路の結節点・乗車エリア（location_type 2〜4）には parent_station が必須です。"
    ),
    Code.JP_PARENT_STATION_NOT_ALLOWED: "駅（location_type 1）には parent_station を設定しません。",
    Code.JP_ROUTE_TEXT_COLOR_PAIR: (
        "route_color を設定したら route_text_color も設定し、設定しないなら両方とも空にします。"
    ),
    Code.JP_FIXED_VALUE: (
        "GTFS-JP で値が決まっている項目です"
        "（agency_timezone は Asia/Tokyo、currency_type は JPY）。"
    ),
    Code.JP_LANGUAGE_NOT_JA: "GTFS-JP では feed_lang・agency_lang に ja を設定します。",
    Code.JP_SHORT_FEED_PERIOD: "有効期間が 7 日以下のフィードは作成しないこととされています。",
    Code.JP_LANGUAGE_CODE_CASE: (
        "言語コードの大文字・小文字が違います（読み仮名は ja-Hrkt）。"
        "このままでは読み仮名・翻訳として扱われません。"
    ),
    Code.FLEX_NOT_VALIDATED: (
        "Flex 拡張を含みます。原本を保持して出力しますが、参照整合性は検査していません。"
    ),
    Code.PASSTHROUGH_FILE_PRESENT: (
        "正規化の対象外のファイルを含みます。原本のまま出力に同梱します。"
    ),
}
