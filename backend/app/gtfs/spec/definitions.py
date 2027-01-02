"""GTFS の全ファイル・全列の定義。

**基準は GTFS 国際標準の必須区分**とし、GTFS-JP の厳しい区分は
`profiles.py` の差分として重ねる（設計書 A-5-5 / B-3）。こうすることで、
国際標準のフィードも GTFS-JP のフィードも同じ列定義で扱える。

Tier D（Flex / フェリー拡張 / 未知ファイル）はここに定義しない。
`dataset_files` に記録して原本 ZIP から素通しする（設計書 D-15）。
"""

from __future__ import annotations

from app.gtfs.spec.types import (
    EnumValue,
    FieldSpec,
    FieldType,
    FileSpec,
    ReadingField,
    Requirement,
    Tier,
)

# よく使う区分の短縮（定義が縦に長くなるため）
REQ = Requirement.REQUIRED
COND = Requirement.CONDITIONALLY_REQUIRED
REC = Requirement.RECOMMENDED
OPT = Requirement.OPTIONAL
FORBID = Requirement.CONDITIONALLY_FORBIDDEN

T = FieldType


def _enum(*pairs: tuple[int | str, str] | tuple[int | str, str, str]) -> tuple[EnumValue, ...]:
    """列挙値の組。3 要素目は英語 UI 用の表示名（GTFS 仕様の呼び方に寄せる）。

    **英語ラベルが無ければ画面は値そのものを出す。** 訳の無い列挙で日本語を
    英語 UI に混ぜるより、`3` と出したほうが混乱しない（列名から意味は追える）。
    """
    return tuple(
        EnumValue(value=item[0], label=item[1], label_en=item[2] if len(item) > 2 else None)
        for item in pairs
    )


# 0/1/2 の三値（情報なし / 可 / 不可）。GTFS で繰り返し現れる形。
_AVAILABILITY = _enum(
    (0, "情報なし", "No information"),
    (1, "可", "Available"),
    (2, "不可", "Not available"),
)

CEMV_SUPPORT_VALUES = frozenset(
    option.value for option in _AVAILABILITY if isinstance(option.value, int)
)

# continuous_pickup / continuous_drop_off
_CONTINUOUS = _enum(
    (0, "フリー乗降可"),
    (1, "フリー乗降不可"),
    (2, "電話予約が必要"),
    (3, "乗車時に運転手へ連絡"),
)

# pickup_type / drop_off_type
_PICKUP = _enum(
    (0, "通常", "Regular"),
    (1, "乗降不可"),
    (2, "電話予約が必要"),
    (3, "運転手へ連絡"),
)


# =============================================================================
FEED_INFO = FileSpec(
    filename="feed_info.txt",
    label_en="Feed info",
    table="feed_info",
    tier=Tier.A,
    requirement=COND,
    label="フィード情報",
    description="データ提供者・版・有効期間を設定する。",
    fields=(
        FieldSpec("feed_publisher_name", T.TEXT, REQ, "提供者名"),
        FieldSpec("feed_publisher_url", T.URL, REQ, "提供者 URL"),
        FieldSpec(
            "feed_lang",
            T.LANGUAGE,
            REQ,
            "言語",
            # 日本のフィードは実質 ja 固定。値は制限しない（国際仕様のため）
            suggestions=("ja", "en"),
            default_value="ja",
        ),
        FieldSpec(
            "default_lang",
            T.LANGUAGE,
            OPT,
            "既定言語",
            # 初期値は置かない。GTFS-JP 4 では「不要」の区分であり、
            # 埋めると使わない指定が増える
            suggestions=("ja", "en"),
        ),
        FieldSpec("feed_start_date", T.DATE, REC, "有効期間の開始"),
        FieldSpec("feed_end_date", T.DATE, REC, "有効期間の終了"),
        FieldSpec("feed_version", T.TEXT, REC, "版"),
        FieldSpec("feed_contact_email", T.EMAIL, OPT, "連絡先メール"),
        FieldSpec("feed_contact_url", T.URL, OPT, "連絡先 URL"),
    ),
    keyword_search_columns=("feed_publisher_name", "feed_version"),
    reading_fields=(ReadingField("feed_publisher_name", Requirement.RECOMMENDED),),
)

AGENCY = FileSpec(
    filename="agency.txt",
    label_en="Agencies",
    table="agency",
    tier=Tier.A,
    requirement=REQ,
    label="事業者",
    fields=(
        FieldSpec("agency_id", T.ID, COND, "事業者 ID"),
        FieldSpec("agency_name", T.TEXT, REQ, "事業者名"),
        FieldSpec("agency_url", T.URL, REQ, "事業者 URL"),
        FieldSpec(
            "agency_timezone",
            T.TIMEZONE,
            REQ,
            "タイムゾーン",
            # **日本の IANA ゾーンは 1 つだけ。** 毎回打たせる意味がないので
            # 初期値に置く。値は制限しない（国際仕様では他のゾーンも正当）
            suggestions=("Asia/Tokyo",),
            default_value="Asia/Tokyo",
        ),
        FieldSpec(
            "agency_lang",
            T.LANGUAGE,
            OPT,
            "言語",
            # GTFS-JP 4 では必須（プロファイルで上書き）。日本の事業者は ja 固定
            suggestions=("ja", "en"),
            default_value="ja",
        ),
        FieldSpec("agency_phone", T.PHONE, OPT, "電話番号"),
        FieldSpec("agency_fare_url", T.URL, OPT, "運賃情報 URL"),
        FieldSpec("agency_email", T.EMAIL, OPT, "メール"),
        FieldSpec("cemv_support", T.ENUM, OPT, "非接触 EMV", enum_values=_AVAILABILITY),
    ),
    primary_gtfs_id="agency_id",
    keyword_search_columns=("agency_id", "agency_name"),
    reading_fields=(ReadingField("agency_name", Requirement.RECOMMENDED),),
)

STOPS = FileSpec(
    filename="stops.txt",
    label_en="Stops",
    table="stops",
    tier=Tier.A,
    requirement=COND,
    label="停留所・駅",
    fields=(
        FieldSpec("stop_id", T.ID, REQ, "停留所 ID"),
        FieldSpec("stop_code", T.TEXT, OPT, "停留所コード"),
        FieldSpec("stop_name", T.TEXT, COND, "停留所名"),
        FieldSpec("tts_stop_name", T.TEXT, OPT, "読み上げ用名称"),
        FieldSpec("stop_desc", T.TEXT, OPT, "説明"),
        FieldSpec("stop_lat", T.LATITUDE, COND, "緯度", min_value=-90, max_value=90),
        FieldSpec("stop_lon", T.LONGITUDE, COND, "経度", min_value=-180, max_value=180),
        FieldSpec("zone_id", T.TEXT, OPT, "運賃ゾーン"),
        FieldSpec("stop_url", T.URL, OPT, "URL"),
        FieldSpec(
            "location_type",
            T.ENUM,
            OPT,
            "種別",
            enum_values=_enum(
                (0, "停留所・のりば", "Stop / platform"),
                (1, "駅・ターミナル", "Station"),
                (2, "出入口", "Entrance / exit"),
                (3, "汎用ノード", "Generic node"),
                (4, "乗降場所", "Boarding area"),
            ),
        ),
        FieldSpec(
            "parent_station",
            T.FOREIGN_ID,
            COND,
            "親駅",
            model_attr="parent_station_pk",
            references="stops.txt",
        ),
        FieldSpec(
            "stop_timezone",
            T.TIMEZONE,
            OPT,
            "タイムゾーン",
            # 初期値は置かない。**空欄は「事業者のゾーンに従う」という意味**
            # であり、埋めてしまうと冗長な指定が増える（GTFS の定義）
            suggestions=("Asia/Tokyo",),
        ),
        FieldSpec(
            "stop_access",
            T.ENUM,
            FORBID,
            "停留所へのアクセス",
            enum_values=_enum(
                (0, "駅の出入口・通路を経由", "Via station entrance or pathways"),
                (1, "道路から直接アクセス", "Direct street access"),
            ),
        ),
        FieldSpec("wheelchair_boarding", T.ENUM, OPT, "車いす乗降", enum_values=_AVAILABILITY),
        FieldSpec(
            "level_id", T.FOREIGN_ID, OPT, "階層", model_attr="level_pk", references="levels.txt"
        ),
        FieldSpec("platform_code", T.TEXT, OPT, "のりば"),
        # stop_times からの集計。**使われていない停留所を一覧で見分けられる
        # ようにする。** 0 件の行は、どの便もこの停留所を通っていない
        # （インポート元で廃止されたが行だけ残っている等）。
        FieldSpec(
            "trip_count",
            T.INTEGER,
            OPT,
            "使用便数",
            label_en="Trips",
            description="この停留所を通る便の数。0 件ならどの便も使っていません。",
            editable=False,
            # 一覧の表示は 1 ページぶんの集計だが、並び替えは相関サブクエリで
            # 全件を対象にできる（`list_query.py::_computed_sort_expression`）。
            sortable=True,
            filterable=False,
            derived=True,
        ),
    ),
    primary_gtfs_id="stop_id",
    keyword_search_columns=("stop_id", "stop_name", "stop_code"),
    # **停留所名の読み仮名は GTFS-JP で必須**（50 音検索に使われる）
    reading_fields=(ReadingField("stop_name", Requirement.REQUIRED),),
)

ROUTES = FileSpec(
    filename="routes.txt",
    label_en="Routes",
    table="routes",
    tier=Tier.A,
    requirement=REQ,
    label="ルート（路線）",
    fields=(
        FieldSpec("route_id", T.ID, REQ, "ルート ID"),
        FieldSpec(
            "agency_id",
            T.FOREIGN_ID,
            COND,
            "事業者",
            model_attr="agency_pk",
            references="agency.txt",
        ),
        FieldSpec("route_short_name", T.TEXT, COND, "系統番号"),
        FieldSpec("route_long_name", T.TEXT, COND, "路線名"),
        FieldSpec("route_desc", T.TEXT, OPT, "説明"),
        FieldSpec(
            "route_type",
            T.ENUM,
            REQ,
            "種別",
            enum_values=_enum(
                (0, "路面電車・ライトレール", "Tram / light rail"),
                (1, "地下鉄", "Subway / metro"),
                (2, "鉄道", "Rail"),
                (3, "バス", "Bus"),
                (4, "フェリー", "Ferry"),
                (5, "ケーブルトラム", "Cable tram"),
                (6, "ロープウェイ", "Aerial lift"),
                (7, "ケーブルカー", "Funicular"),
                (11, "トロリーバス", "Trolleybus"),
                (12, "モノレール", "Monorail"),
            ),
        ),
        FieldSpec("route_url", T.URL, OPT, "URL"),
        FieldSpec("route_color", T.COLOR, OPT, "路線色"),
        FieldSpec("route_text_color", T.COLOR, OPT, "文字色"),
        FieldSpec("route_sort_order", T.INTEGER, OPT, "表示順"),
        FieldSpec("continuous_pickup", T.ENUM, FORBID, "フリー乗車", enum_values=_CONTINUOUS),
        FieldSpec("continuous_drop_off", T.ENUM, FORBID, "フリー降車", enum_values=_CONTINUOUS),
        FieldSpec("network_id", T.TEXT, FORBID, "ネットワーク"),
        FieldSpec(
            "cemv_support",
            T.ENUM,
            OPT,
            "非接触 EMV",
            enum_values=_AVAILABILITY,
        ),
        # --- GTFS-JP 拡張 ---
        # 第2版までと第3版以降で意味が異なる。値の自動変換はしない。
        FieldSpec(
            "jp_parent_route_id",
            T.TEXT,
            OPT,
            "親路線 ID（JP）",
            description="版によって意味が異なる。第2版以前のデータでは INFO を出す。",
            jp_extension=True,
        ),
    ),
    primary_gtfs_id="route_id",
    keyword_search_columns=("route_id", "route_short_name", "route_long_name"),
    reading_fields=(
        ReadingField("route_short_name", Requirement.RECOMMENDED),
        ReadingField("route_long_name", Requirement.RECOMMENDED),
    ),
)

TRIPS = FileSpec(
    filename="trips.txt",
    label_en="Trips",
    table="trips",
    tier=Tier.A,
    requirement=REQ,
    label="便",
    fields=(
        FieldSpec("trip_id", T.ID, REQ, "便 ID"),
        # `stop_times` からの集計（最初の停留所の出発時刻）。**一覧だけで発車が
        # 早い便を見分けたい**という要望のための列。Export には書かない
        # （`derived`）。stop_times は数百万行規模になりうるため、一覧のページ
        # ごとに 1 回のバッチ集計で埋める（行ごとに問い合わせない）。
        FieldSpec(
            "first_departure_time",
            T.TIME,
            OPT,
            "始発時刻",
            label_en="First departure",
            description="この便の最初の停留所の出発時刻（stop_times から集計）。",
            editable=False,
            sortable=False,
            filterable=False,
            derived=True,
        ),
        FieldSpec(
            "route_id", T.FOREIGN_ID, REQ, "ルート", model_attr="route_pk", references="routes.txt"
        ),
        FieldSpec(
            "service_id",
            T.FOREIGN_ID,
            REQ,
            "運行日",
            model_attr="service_pk",
            # ファイル名を書く（`references` は GTFS のファイル名という約束）。
            # **画面が参照先として使う表は registry の Reference が決める** —
            # 実体は services（運行日 ID の受け皿）である
            references="calendar.txt",
        ),
        FieldSpec("trip_headsign", T.TEXT, OPT, "行先"),
        FieldSpec("trip_short_name", T.TEXT, OPT, "便名"),
        FieldSpec(
            "direction_id",
            T.ENUM,
            OPT,
            "方向",
            # **GTFS-JP は 0 = 復路、1 = 往路**（第4.0版 trips.txt [JP]）。国際仕様は
            # 0/1 の意味を決めておらず、以前は逆（0 = 往路）に表示していたため、
            # 画面で「往路」を選ぶと仕様とは逆の値が保存されていた
            enum_values=_enum(
                (0, "復路", "Inbound"),
                (1, "往路", "Outbound"),
            ),
        ),
        FieldSpec("block_id", T.TEXT, OPT, "運用 ID"),
        FieldSpec(
            "shape_id",
            T.FOREIGN_ID,
            COND,
            "経路形状",
            model_attr="shape_pk",
            references="shapes.txt",
        ),
        FieldSpec("wheelchair_accessible", T.ENUM, OPT, "車いす乗車", enum_values=_AVAILABILITY),
        FieldSpec("safe_duration_factor", T.FLOAT, OPT, "オンデマンド所要時間の係数"),
        FieldSpec("safe_duration_offset", T.FLOAT, OPT, "オンデマンド所要時間の加算秒"),
        FieldSpec("bikes_allowed", T.ENUM, OPT, "自転車持込", enum_values=_AVAILABILITY),
        FieldSpec("cars_allowed", T.ENUM, OPT, "自動車搭載", enum_values=_AVAILABILITY),
        # --- GTFS-JP 拡張 ---
        # jp_pattern_id は第4.0版でも本体仕様に残る（バスロケで使われるため）
        FieldSpec(
            "jp_pattern_id",
            T.TEXT,
            OPT,
            "停車パターン ID（JP）",
            description="往路・復路・経由違い・途中始発／止まりを区別する。",
            jp_extension=True,
        ),
        FieldSpec(
            "jp_trip_desc",
            T.TEXT,
            OPT,
            "便の情報（JP）",
            description="例「学校休業日には運休します。」",
            jp_extension=True,
        ),
        FieldSpec("jp_trip_desc_symbol", T.TEXT, OPT, "便の記号（JP）", jp_extension=True),
        FieldSpec(
            "jp_office_id",
            T.FOREIGN_ID,
            OPT,
            "営業所（JP）",
            model_attr="jp_office_pk",
            references="office_jp.txt",
            jp_extension=True,
            legacy_jp=True,
        ),
    ),
    primary_gtfs_id="trip_id",
    keyword_search_columns=("trip_id", "trip_headsign", "trip_short_name"),
    reading_fields=(ReadingField("trip_headsign", Requirement.RECOMMENDED),),
)

STOP_TIMES = FileSpec(
    filename="stop_times.txt",
    label_en="Stop times",
    table="stop_times",
    tier=Tier.A,
    requirement=REQ,
    label="発着時刻",
    description="本システムで最大のテーブル。1 Dataset で数百万行になりうる。",
    fields=(
        FieldSpec("trip_id", T.FOREIGN_ID, REQ, "便", model_attr="trip_pk", references="trips.txt"),
        # 24 時間超（25:30:00 等）を扱う。内部は秒の整数。
        FieldSpec("arrival_time", T.TIME, COND, "到着時刻"),
        FieldSpec("departure_time", T.TIME, COND, "出発時刻"),
        FieldSpec(
            "stop_id", T.FOREIGN_ID, COND, "停留所", model_attr="stop_pk", references="stops.txt"
        ),
        FieldSpec("stop_sequence", T.INTEGER, REQ, "順序", min_value=0),
        FieldSpec("stop_headsign", T.TEXT, OPT, "行先（区間）"),
        # **既定は「通常」。** 空欄も GTFS 上は 0（通常）と同じ意味だが、大半の
        # 停車が通常乗降であり、数百行を 1 行ずつ選ばせる意味が無い
        # （`route_type` のような「0 が別の意味を持つ」列とは事情が違う）
        FieldSpec("pickup_type", T.ENUM, OPT, "乗車", enum_values=_PICKUP, default_value="0"),
        FieldSpec("drop_off_type", T.ENUM, OPT, "降車", enum_values=_PICKUP, default_value="0"),
        FieldSpec("continuous_pickup", T.ENUM, FORBID, "フリー乗車", enum_values=_CONTINUOUS),
        FieldSpec("continuous_drop_off", T.ENUM, FORBID, "フリー降車", enum_values=_CONTINUOUS),
        FieldSpec(
            "shape_dist_traveled",
            T.FLOAT,
            OPT,
            "走行距離",
            description="初期版では自動更新しない（要件23）。明示的な再計算のみ。",
            min_value=0,
        ),
        FieldSpec(
            "timepoint",
            T.ENUM,
            OPT,
            "時刻の正確さ",
            enum_values=_enum(
                (0, "概算"),
                (1, "正確"),
            ),
            # ダイヤ通りに秒まで決まっているのが通常の使い方であり、空欄のまま
            # 出力すると外部バリデータ（MobilityData 等）に指摘される。
            default_value="1",
        ),
    ),
    keyword_search_columns=("trip_id", "stop_id", "stop_headsign"),
    reading_fields=(ReadingField("stop_headsign", Requirement.RECOMMENDED),),
)

CALENDAR = FileSpec(
    filename="calendar.txt",
    label_en="Calendar",
    table="calendar",
    tier=Tier.A,
    requirement=COND,
    label="運行日（曜日）",
    fields=(
        FieldSpec("service_id", T.ID, REQ, "運行日 ID", model_attr="service_pk"),
        *[
            FieldSpec(
                day,
                T.ENUM,
                REQ,
                label,
                enum_values=_enum((0, "運休", "Not running"), (1, "運行", "Running")),
            )
            for day, label in (
                ("monday", "月"),
                ("tuesday", "火"),
                ("wednesday", "水"),
                ("thursday", "木"),
                ("friday", "金"),
                ("saturday", "土"),
                ("sunday", "日"),
            )
        ],
        FieldSpec("start_date", T.DATE, REQ, "開始日"),
        FieldSpec("end_date", T.DATE, REQ, "終了日"),
    ),
    primary_gtfs_id="service_id",
    keyword_search_columns=("service_id", "start_date", "end_date"),
)

CALENDAR_DATES = FileSpec(
    filename="calendar_dates.txt",
    label_en="Calendar exceptions",
    table="calendar_dates",
    tier=Tier.A,
    requirement=COND,
    label="運行日の例外",
    fields=(
        FieldSpec(
            "service_id",
            T.FOREIGN_ID,
            REQ,
            "運行日",
            model_attr="service_pk",
            # ファイル名を書く（`references` は GTFS のファイル名という約束）。
            # **画面が参照先として使う表は registry の Reference が決める** —
            # 実体は services（運行日 ID の受け皿）である
            references="calendar.txt",
        ),
        FieldSpec("date", T.DATE, REQ, "日付"),
        FieldSpec(
            "exception_type",
            T.ENUM,
            REQ,
            "例外",
            enum_values=_enum(
                (1, "運行を追加"),
                (2, "運休", "Service removed"),
            ),
        ),
    ),
    keyword_search_columns=("service_id", "date"),
)

SHAPES = FileSpec(
    filename="shapes.txt",
    label_en="Shape points",
    table="shape_points",
    tier=Tier.A,
    requirement=OPT,
    label="経路形状",
    description="shapes（shape_id の実体）と shape_points（点列）に分けて保持する。",
    fields=(
        FieldSpec("shape_id", T.ID, REQ, "形状 ID", model_attr="shape_pk"),
        FieldSpec("shape_pt_lat", T.LATITUDE, REQ, "緯度", min_value=-90, max_value=90),
        FieldSpec("shape_pt_lon", T.LONGITUDE, REQ, "経度", min_value=-180, max_value=180),
        FieldSpec("shape_pt_sequence", T.INTEGER, REQ, "順序", min_value=0),
        FieldSpec("shape_dist_traveled", T.FLOAT, OPT, "累積距離", min_value=0),
    ),
    primary_gtfs_id="shape_id",
    keyword_search_columns=("shape_id",),
)

FREQUENCIES = FileSpec(
    filename="frequencies.txt",
    label_en="Frequencies",
    table="frequencies",
    tier=Tier.A,
    requirement=OPT,
    label="運行間隔",
    fields=(
        FieldSpec("trip_id", T.FOREIGN_ID, REQ, "便", model_attr="trip_pk", references="trips.txt"),
        FieldSpec("start_time", T.TIME, REQ, "開始時刻"),
        FieldSpec("end_time", T.TIME, REQ, "終了時刻"),
        FieldSpec("headway_secs", T.INTEGER, REQ, "運行間隔（秒）", min_value=1),
        FieldSpec(
            "exact_times",
            T.ENUM,
            OPT,
            "時刻の扱い",
            enum_values=_enum(
                (0, "頻度ベース"),
                (1, "正確な時刻"),
            ),
        ),
    ),
    keyword_search_columns=("trip_id",),
)

TRANSFERS = FileSpec(
    filename="transfers.txt",
    label_en="Transfers",
    table="transfers",
    tier=Tier.A,
    requirement=OPT,
    label="乗換",
    fields=(
        FieldSpec(
            "from_stop_id",
            T.FOREIGN_ID,
            COND,
            "乗換元停留所",
            model_attr="from_stop_pk",
            references="stops.txt",
        ),
        FieldSpec(
            "to_stop_id",
            T.FOREIGN_ID,
            COND,
            "乗換先停留所",
            model_attr="to_stop_pk",
            references="stops.txt",
        ),
        FieldSpec(
            "from_route_id",
            T.FOREIGN_ID,
            OPT,
            "乗換元ルート",
            model_attr="from_route_pk",
            references="routes.txt",
        ),
        FieldSpec(
            "to_route_id",
            T.FOREIGN_ID,
            OPT,
            "乗換先ルート",
            model_attr="to_route_pk",
            references="routes.txt",
        ),
        FieldSpec(
            "from_trip_id",
            T.FOREIGN_ID,
            OPT,
            "乗換元便",
            model_attr="from_trip_pk",
            references="trips.txt",
        ),
        FieldSpec(
            "to_trip_id",
            T.FOREIGN_ID,
            OPT,
            "乗換先便",
            model_attr="to_trip_pk",
            references="trips.txt",
        ),
        FieldSpec(
            "transfer_type",
            T.ENUM,
            REQ,
            "乗換種別",
            enum_values=_enum(
                (0, "推奨乗換地点"),
                (1, "時間調整あり"),
                (2, "最低乗換時間が必要"),
                (3, "乗換不可"),
                (4, "同一車両で継続"),
                (5, "同一車両で乗り換え"),
            ),
        ),
        FieldSpec("min_transfer_time", T.INTEGER, OPT, "最低乗換時間（秒）", min_value=0),
    ),
    keyword_search_columns=(
        "from_stop_id",
        "to_stop_id",
        "from_route_id",
        "to_route_id",
        "from_trip_id",
        "to_trip_id",
    ),
)

FARE_ATTRIBUTES = FileSpec(
    filename="fare_attributes.txt",
    label_en="Fares",
    table="fare_attributes",
    tier=Tier.A,
    requirement=OPT,
    label="運賃",
    fields=(
        FieldSpec("fare_id", T.ID, REQ, "運賃 ID"),
        FieldSpec("price", T.CURRENCY_AMOUNT, REQ, "金額", min_value=0),
        FieldSpec("currency_type", T.CURRENCY_CODE, REQ, "通貨"),
        FieldSpec(
            "payment_method",
            T.ENUM,
            REQ,
            "支払方法",
            enum_values=_enum(
                (0, "乗車時に支払い"),
                (1, "事前購入"),
            ),
        ),
        FieldSpec(
            "transfers",
            T.ENUM,
            REQ,
            "乗換回数",
            enum_values=_enum(
                (0, "乗換不可"),
                (1, "1 回まで"),
                (2, "2 回まで"),
            ),
            description="空欄は乗換回数無制限を意味する。0 と区別する必要がある。",
        ),
        FieldSpec(
            "agency_id",
            T.FOREIGN_ID,
            COND,
            "事業者",
            model_attr="agency_pk",
            references="agency.txt",
        ),
        FieldSpec("transfer_duration", T.INTEGER, OPT, "乗換有効時間（秒）", min_value=0),
        # `fare_rules` からの集計。**運賃 ID だけでは何に効く運賃か分からない**
        # （UI 設計 6-1）。Export には書かない（`derived`）
        FieldSpec(
            "route_label",
            T.TEXT,
            OPT,
            "適用路線",
            label_en="Applies to",
            description="fare_rules から求めた適用先。均一運賃・規則未設定もここに出る。",
            editable=False,
            sortable=False,
            filterable=False,
            derived=True,
        ),
    ),
    primary_gtfs_id="fare_id",
    keyword_search_columns=("fare_id",),
)

FARE_RULES = FileSpec(
    filename="fare_rules.txt",
    label_en="Fare rules",
    table="fare_rules",
    tier=Tier.A,
    requirement=OPT,
    label="運賃の適用規則",
    fields=(
        FieldSpec(
            "fare_id",
            T.FOREIGN_ID,
            REQ,
            "運賃",
            model_attr="fare_pk",
            references="fare_attributes.txt",
        ),
        FieldSpec(
            "route_id",
            T.FOREIGN_ID,
            OPT,
            "ルート",
            model_attr="route_pk",
            references="routes.txt",
        ),
        FieldSpec("origin_id", T.TEXT, OPT, "発地ゾーン"),
        FieldSpec("destination_id", T.TEXT, OPT, "着地ゾーン"),
        FieldSpec("contains_id", T.TEXT, OPT, "経由ゾーン"),
    ),
    keyword_search_columns=(
        "fare_id",
        "route_id",
        "origin_id",
        "destination_id",
        "contains_id",
    ),
)

LICENSES = FileSpec(
    filename="licenses.txt",
    label_en="Licenses",
    table="licenses",
    tier=Tier.B,
    requirement=OPT,
    label="ライセンス",
    description="フィード全体または個別ファイルに適用するライセンスを指定する。",
    fields=(
        FieldSpec("licensed_table_name", T.TEXT, OPT, "対象テーブル（空欄はフィード全体）"),
        FieldSpec("license_spdx_id", T.TEXT, FORBID, "SPDX ライセンス ID"),
        FieldSpec("custom_license_url", T.URL, FORBID, "独自ライセンスの URL"),
    ),
    keyword_search_columns=("licensed_table_name", "license_spdx_id", "custom_license_url"),
)


TRANSLATIONS = FileSpec(
    filename="translations.txt",
    label_en="Translations",
    table="translations",
    tier=Tier.A,
    requirement=OPT,
    label="読み仮名・翻訳",
    description=(
        "GTFS-JP では必須。停留所名の読み仮名（ja-Hrkt）が必須で、"
        "50 音検索に使われる。record_id 方式と field_value 方式の 2 通りがあり、"
        "併存時は record_id 方式が優先される。"
    ),
    fields=(
        FieldSpec("table_name", T.TEXT, REQ, "対象ファイル"),
        FieldSpec("field_name", T.TEXT, REQ, "対象フィールド"),
        FieldSpec(
            "language",
            T.LANGUAGE,
            REQ,
            "言語",
            # **初期値は置かない。** この列は「読み（ja-Hrkt）」「英訳（en）」の
            # どちらを入れる行なのかで変わり、どちらかに寄せると取り違えを招く。
            # 候補だけ出す（読み仮名は専用画面で扱うため、ここは補助的な入口）
            suggestions=("ja-Hrkt", "en", "ja"),
        ),
        FieldSpec("translation", T.TEXT, REQ, "訳語・読み"),
        FieldSpec("record_id", T.TEXT, COND, "対象レコード ID"),
        FieldSpec("record_sub_id", T.TEXT, COND, "サブ ID"),
        FieldSpec("field_value", T.TEXT, COND, "対象の値"),
    ),
    keyword_search_columns=("translation", "field_value"),
)

ATTRIBUTIONS = FileSpec(
    filename="attributions.txt",
    label_en="Attributions",
    table="attributions",
    tier=Tier.A,
    requirement=OPT,
    label="権利表記",
    fields=(
        FieldSpec("attribution_id", T.ID, OPT, "権利表記 ID"),
        FieldSpec(
            "agency_id",
            T.FOREIGN_ID,
            OPT,
            "事業者",
            model_attr="agency_pk",
            references="agency.txt",
        ),
        FieldSpec(
            "route_id",
            T.FOREIGN_ID,
            OPT,
            "ルート",
            model_attr="route_pk",
            references="routes.txt",
        ),
        FieldSpec("trip_id", T.FOREIGN_ID, OPT, "便", model_attr="trip_pk", references="trips.txt"),
        FieldSpec("organization_name", T.TEXT, REQ, "組織名"),
        FieldSpec(
            "is_producer",
            T.ENUM,
            OPT,
            "データ作成者",
            enum_values=_enum(
                (0, "いいえ"),
                (1, "はい"),
            ),
        ),
        FieldSpec(
            "is_operator",
            T.ENUM,
            OPT,
            "運行事業者",
            enum_values=_enum(
                (0, "いいえ"),
                (1, "はい"),
            ),
        ),
        FieldSpec(
            "is_authority",
            T.ENUM,
            OPT,
            "公的機関",
            enum_values=_enum(
                (0, "いいえ"),
                (1, "はい"),
            ),
        ),
        FieldSpec("attribution_url", T.URL, OPT, "URL"),
        FieldSpec("attribution_email", T.EMAIL, OPT, "メール"),
        FieldSpec("attribution_phone", T.PHONE, OPT, "電話番号"),
    ),
    primary_gtfs_id="attribution_id",
    keyword_search_columns=("organization_name",),
    reading_fields=(ReadingField("organization_name", Requirement.RECOMMENDED),),
)

# --- Tier B: Pathways 拡張 ---------------------------------------------------
LEVELS = FileSpec(
    filename="levels.txt",
    label_en="Levels",
    table="levels",
    tier=Tier.B,
    requirement=COND,
    label="階層",
    fields=(
        FieldSpec("level_id", T.ID, REQ, "階層 ID"),
        FieldSpec("level_index", T.FLOAT, REQ, "階数"),
        FieldSpec("level_name", T.TEXT, OPT, "階層名"),
    ),
    primary_gtfs_id="level_id",
    keyword_search_columns=("level_id", "level_name"),
)

PATHWAYS = FileSpec(
    filename="pathways.txt",
    label_en="Pathways",
    table="pathways",
    tier=Tier.B,
    requirement=OPT,
    label="構内通路",
    description="GTFS-JP では、データ作成者が自ら管理する経路のみ作成する前提。",
    fields=(
        FieldSpec("pathway_id", T.ID, REQ, "通路 ID"),
        FieldSpec(
            "from_stop_id",
            T.FOREIGN_ID,
            REQ,
            "起点",
            model_attr="from_stop_pk",
            references="stops.txt",
        ),
        FieldSpec(
            "to_stop_id",
            T.FOREIGN_ID,
            REQ,
            "終点",
            model_attr="to_stop_pk",
            references="stops.txt",
        ),
        FieldSpec(
            "pathway_mode",
            T.ENUM,
            REQ,
            "種類",
            enum_values=_enum(
                (1, "通路"),
                (2, "階段"),
                (3, "動く歩道"),
                (4, "エスカレーター"),
                (5, "エレベーター"),
                (6, "改札"),
                (7, "出口専用改札"),
            ),
        ),
        FieldSpec(
            "is_bidirectional",
            T.ENUM,
            REQ,
            "双方向",
            enum_values=_enum(
                (0, "一方向"),
                (1, "双方向"),
            ),
        ),
        FieldSpec("length", T.FLOAT, OPT, "距離（m）", min_value=0),
        FieldSpec("traversal_time", T.INTEGER, OPT, "所要時間（秒）", min_value=0),
        FieldSpec("stair_count", T.INTEGER, OPT, "段数"),
        FieldSpec("max_slope", T.FLOAT, OPT, "最大勾配"),
        FieldSpec("min_width", T.FLOAT, OPT, "最小幅（m）", min_value=0),
        FieldSpec("signposted_as", T.TEXT, OPT, "案内表示"),
        FieldSpec("reversed_signposted_as", T.TEXT, OPT, "逆方向の案内表示"),
    ),
    primary_gtfs_id="pathway_id",
    keyword_search_columns=("pathway_id", "signposted_as"),
)

# --- Tier C: GTFS-JP 旧版の拡張ファイル（設計書 D-14）------------------------
AGENCY_JP = FileSpec(
    filename="agency_jp.txt",
    label_en="Agency details (JP legacy)",
    table="jp_agency_info",
    tier=Tier.C,
    requirement=OPT,
    label="事業者追加情報（JP・旧版）",
    legacy_jp=True,
    description="初版〜第3版。第4.0版では作成不要だが Import は対応する。",
    fields=(
        FieldSpec(
            "agency_id",
            T.FOREIGN_ID,
            REQ,
            "事業者",
            model_attr="agency_pk",
            references="agency.txt",
            jp_extension=True,
        ),
        FieldSpec("agency_official_name", T.TEXT, OPT, "正式名称", jp_extension=True),
        FieldSpec("agency_zip_number", T.TEXT, OPT, "郵便番号", jp_extension=True),
        FieldSpec("agency_address", T.TEXT, OPT, "住所", jp_extension=True),
        FieldSpec("agency_president_pos", T.TEXT, OPT, "代表者肩書", jp_extension=True),
        FieldSpec("agency_president_name", T.TEXT, OPT, "代表者名", jp_extension=True),
    ),
    keyword_search_columns=("agency_official_name",),
)

OFFICE_JP = FileSpec(
    filename="office_jp.txt",
    label_en="Offices (JP legacy)",
    table="jp_offices",
    tier=Tier.C,
    requirement=OPT,
    label="営業所（JP・旧版）",
    legacy_jp=True,
    fields=(
        FieldSpec("office_id", T.ID, REQ, "営業所 ID", jp_extension=True),
        FieldSpec("office_name", T.TEXT, REQ, "営業所名", jp_extension=True),
        FieldSpec("office_url", T.URL, OPT, "URL", jp_extension=True),
        FieldSpec("office_phone", T.PHONE, OPT, "電話番号", jp_extension=True),
    ),
    primary_gtfs_id="office_id",
    keyword_search_columns=("office_id", "office_name"),
)

PATTERN_JP = FileSpec(
    filename="pattern_jp.txt",
    label_en="Stop patterns (JP legacy)",
    table="jp_patterns",
    tier=Tier.C,
    requirement=OPT,
    label="停車パターン（JP・旧版）",
    legacy_jp=True,
    description=(
        "第3版。第4.0版でファイルは廃止されたが、jp_pattern_id は trips.txt の"
        "フィールドとして本体仕様に残る。マスタ行が無いのが第4.0版の正常な状態。"
    ),
    fields=(
        FieldSpec("jp_pattern_id", T.ID, REQ, "停車パターン ID", jp_extension=True),
        FieldSpec("route_update_date", T.DATE, OPT, "ダイヤ改正日", jp_extension=True),
        FieldSpec("origin_stop", T.TEXT, OPT, "起点名", jp_extension=True),
        FieldSpec("via_stop", T.TEXT, OPT, "経過地名", jp_extension=True),
        FieldSpec("destination_stop", T.TEXT, OPT, "終点名", jp_extension=True),
    ),
    primary_gtfs_id="jp_pattern_id",
    keyword_search_columns=("jp_pattern_id", "origin_stop", "destination_stop"),
)

ROUTES_JP = FileSpec(
    filename="routes_jp.txt",
    label_en="Route details (JP legacy)",
    table="jp_route_info",
    tier=Tier.C,
    requirement=OPT,
    label="経路追加情報（JP・第2版まで）",
    legacy_jp=True,
    description="第3版で pattern_jp.txt へ統合され消滅した。",
    fields=(
        FieldSpec(
            "route_id",
            T.FOREIGN_ID,
            REQ,
            "ルート",
            model_attr="route_pk",
            references="routes.txt",
            jp_extension=True,
        ),
        FieldSpec("route_update_date", T.DATE, OPT, "ダイヤ改正日", jp_extension=True),
        FieldSpec("origin_stop", T.TEXT, OPT, "起点名", jp_extension=True),
        FieldSpec("via_stop", T.TEXT, OPT, "経過地名", jp_extension=True),
        FieldSpec("destination_stop", T.TEXT, OPT, "終点名", jp_extension=True),
    ),
    keyword_search_columns=("origin_stop", "destination_stop"),
)


# =============================================================================
# 全ファイル。Import はこの依存順で処理する（設計書 G-1）。
# 親を先に作らないと参照解決ができない。
# =============================================================================
ALL_FILES: tuple[FileSpec, ...] = (
    FEED_INFO,
    AGENCY,
    AGENCY_JP,
    LEVELS,
    STOPS,
    PATHWAYS,
    ROUTES,
    ROUTES_JP,
    CALENDAR,
    CALENDAR_DATES,
    SHAPES,
    OFFICE_JP,
    PATTERN_JP,
    TRIPS,
    STOP_TIMES,
    FREQUENCIES,
    TRANSFERS,
    FARE_ATTRIBUTES,
    FARE_RULES,
    TRANSLATIONS,
    LICENSES,
    ATTRIBUTIONS,
)

# Import の処理順（= ALL_FILES の順序）。参照される側が先に来る。
IMPORT_ORDER: tuple[str, ...] = tuple(spec.filename for spec in ALL_FILES)
