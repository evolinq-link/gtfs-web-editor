"""テスト用の最小 GTFS フィードを生成する。

    python tests/fixtures/build_fixtures.py

**手書きの CSV をリポジトリへ直接置かず生成する理由**は、BOM・CRLF・Shift_JIS の
差を意図的に作り込む必要があり、エディタや Git の改行変換で壊れやすいからである。
生成スクリプトなら「何を意図した fixture か」がコードとして残る。

生成されるフィード:
  mini_feed_jp4           第4.0版。24時間超時刻・未知列・quoted CSV・BOM を含む
  mini_feed_jp3           第3版。pattern_jp / agency_jp / office_jp を追加
  mini_feed_jp2           第2版。routes_jp を追加（pattern_jp は無い）
  mini_feed_international 国際標準。translations と fare_attributes が無い
  mini_feed_broken        壊れたフィード。参照切れ・重複 ID・不正値・LF 改行
  mini_feed_sjis          Shift_JIS（CP932）の stops.txt
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).parent / "gtfs"
CRLF = "\r\n"


def write(
    path: pathlib.Path,
    rows: list[str],
    *,
    bom: bool = False,
    newline: str = CRLF,
    encoding: str = "utf-8",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = newline.join(rows) + newline
    data = body.encode(encoding)
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)


def core(base: pathlib.Path) -> None:
    """どの版にも共通の内容。"""
    # BOM 付きを 1 ファイル混ぜる（要件11）
    write(
        base / "feed_info.txt",
        [
            "feed_publisher_name,feed_publisher_url,feed_lang,"
            "feed_start_date,feed_end_date,feed_version",
            "サンプル交通,https://example.jp,ja,20260401,20260930,2026-04-01",
        ],
        bom=True,
    )

    write(
        base / "agency.txt",
        [
            "agency_id,agency_name,agency_url,agency_timezone,agency_lang",
            "A1,サンプル交通,https://example.jp,Asia/Tokyo,ja",
        ],
    )

    # memo は未知列（破棄されず extra_fields へ入ることを確認する）
    write(
        base / "stops.txt",
        [
            "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station,zone_id,memo",
            "ST,サンプル駅,35.681000,139.767000,1,,,親駅",
            "S1,サンプル駅前,35.681200,139.767100,0,ST,Z1,のりば1",
            "S2,市役所前,35.685000,139.770000,0,,Z1,",
            "S3,中央病院,35.690000,139.775000,0,,Z2,",
        ],
    )

    write(
        base / "routes.txt",
        [
            "route_id,agency_id,route_short_name,route_long_name,route_type,"
            # 第4.0版: route_color を設定したら route_text_color も設定する [JP]
            "route_color,route_text_color,jp_parent_route_id",
            "R1,A1,15,市内循環線,3,0066CC,FFFFFF,100",
        ],
    )

    write(
        base / "calendar.txt",
        [
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            "start_date,end_date",
            "WEEKDAY,1,1,1,1,1,0,0,20260401,20260930",
        ],
    )

    write(
        base / "calendar_dates.txt",
        [
            "service_id,date,exception_type",
            "WEEKDAY,20260429,2",
            "WEEKDAY,20260502,1",
        ],
    )

    write(
        base / "shapes.txt",
        [
            "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence,shape_dist_traveled",
            "SHP1,35.681200,139.767100,1,0",
            "SHP1,35.685000,139.770000,2,500",
            "SHP1,35.690000,139.775000,3,1100",
        ],
    )

    # 行先にカンマを含む（quoted CSV）
    write(
        base / "trips.txt",
        [
            "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id,"
            "jp_pattern_id,jp_trip_desc,jp_trip_desc_symbol",
            'R1,WEEKDAY,T1,"中央病院（市役所経由）",0,SHP1,8,,',
            'R1,WEEKDAY,T2,"中央病院（市役所経由）",0,SHP1,8,学校休業日運休,▲',
        ],
    )

    # T2 は深夜便。24 時間超の時刻を含む（要件11）
    # 2 行目は秒省略（7:05）を混ぜる
    write(
        base / "stop_times.txt",
        [
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence,timepoint",
            "T1,07:00:00,07:00:00,S1,1,1",
            "T1,7:05,7:05,S2,2,0",
            "T1,07:12:00,07:12:00,S3,3,1",
            "T2,24:50:00,24:50:00,S1,1,1",
            "T2,25:00:00,25:00:00,S2,2,0",
            "T2,25:30:00,25:30:00,S3,3,1",
        ],
    )

    write(
        base / "fare_attributes.txt",
        [
            "fare_id,price,currency_type,payment_method,transfers,agency_id",
            "F1,220,JPY,0,0,A1",
        ],
    )

    write(
        base / "translations.txt",
        [
            "table_name,field_name,language,translation,record_id",
            "stops,stop_name,ja-Hrkt,さんぷるえき,ST",
            "stops,stop_name,ja-Hrkt,さんぷるえきまえ,S1",
            "stops,stop_name,ja-Hrkt,しやくしょまえ,S2",
            "stops,stop_name,ja-Hrkt,ちゅうおうびょういん,S3",
            "stops,stop_name,en,Sample Station,ST",
            "stops,stop_name,en,Sample Ekimae,S1",
            "stops,stop_name,en,Shiyakushomae,S2",
            "stops,stop_name,en,Chuo Byoin,S3",
            "routes,route_long_name,ja-Hrkt,しないじゅんかんせん,R1",
            "routes,route_short_name,ja-Hrkt,じゅうご,R1",
            "agency,agency_name,ja-Hrkt,さんぷるこうつう,A1",
            "trips,trip_headsign,ja-Hrkt,ちゅうおうびょういん,T1",
            "trips,trip_headsign,ja-Hrkt,ちゅうおうびょういん,T2",
        ],
    )

    write(
        base / "attributions.txt",
        [
            "attribution_id,organization_name,is_producer,is_operator",
            "AT1,サンプル交通,1,1",
        ],
    )


def build_jp4() -> None:
    core(ROOT / "mini_feed_jp4")


def build_jp3() -> None:
    base = ROOT / "mini_feed_jp3"
    core(base)
    write(
        base / "agency_jp.txt",
        [
            "agency_id,agency_official_name,agency_zip_number,agency_address,"
            "agency_president_pos,agency_president_name",
            "A1,サンプル交通株式会社,1050012,東京都千代田区霞が関一丁目２番３号,"
            "代表取締役,山田太郎",
        ],
    )
    write(
        base / "office_jp.txt",
        [
            "office_id,office_name,office_url,office_phone",
            "OF1,中央営業所,https://example.jp/office,03-1234-5678",
        ],
    )
    write(
        base / "pattern_jp.txt",
        [
            "jp_pattern_id,route_update_date,origin_stop,via_stop,destination_stop",
            "8,20260401,サンプル駅前,市役所前,中央病院",
        ],
    )
    write(
        base / "trips.txt",
        [
            "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id,"
            "jp_pattern_id,jp_office_id,jp_trip_desc,jp_trip_desc_symbol",
            'R1,WEEKDAY,T1,"中央病院（市役所経由）",0,SHP1,8,OF1,,',
            'R1,WEEKDAY,T2,"中央病院（市役所経由）",0,SHP1,8,OF1,学校休業日運休,▲',
        ],
    )


def build_jp2() -> None:
    base = ROOT / "mini_feed_jp2"
    core(base)
    write(
        base / "agency_jp.txt",
        [
            "agency_id,agency_official_name,agency_zip_number,agency_address,"
            "agency_president_pos,agency_president_name",
            "A1,サンプル交通株式会社,1050012,東京都千代田区霞が関一丁目２番３号,"
            "代表取締役,山田太郎",
        ],
    )
    # 第3版で pattern_jp.txt へ統合され消滅したファイル
    write(
        base / "routes_jp.txt",
        [
            "route_id,route_update_date,origin_stop,via_stop,destination_stop",
            "R1,20260401,サンプル駅前,市役所前,中央病院",
        ],
    )


def build_international() -> None:
    base = ROOT / "mini_feed_international"
    core(base)
    (base / "translations.txt").unlink(missing_ok=True)
    (base / "fare_attributes.txt").unlink(missing_ok=True)
    write(
        base / "routes.txt",
        [
            "route_id,agency_id,route_short_name,route_long_name,route_type",
            "R1,A1,15,City Loop,3",
        ],
    )
    write(
        base / "trips.txt",
        [
            "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id",
            "R1,WEEKDAY,T1,Chuo Hospital,0,SHP1",
            "R1,WEEKDAY,T2,Chuo Hospital,0,SHP1",
        ],
    )


def build_broken() -> None:
    """壊れたフィード。**取り込めることが要件12 の前提である。**"""
    base = ROOT / "mini_feed_broken"
    lf = "\n"

    write(
        base / "agency.txt",
        [
            "agency_id,agency_name,agency_url,agency_timezone",
            "A1,壊れ交通,https://example.jp,Asia/Tokyo",
        ],
        newline=lf,
    )
    write(
        base / "stops.txt",
        [
            "stop_id,stop_name,stop_lat,stop_lon,parent_station",
            "S1,あ駅,35.0,139.0,",
            "S1,重複した停留所,35.1,139.1,",
            "S2,緯度が範囲外,999,139.2,",
            "S3,座標なし,,,",
            "S4,親が居ない,35.3,139.3,S_NOTEXIST",
        ],
        newline=lf,
    )
    write(
        base / "routes.txt",
        ["route_id,route_short_name,route_type", "R1,1,3"],
        newline=lf,
    )
    write(
        base / "calendar.txt",
        [
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            "start_date,end_date",
            "WEEKDAY,1,1,1,1,1,0,0,20260401,20260930",
        ],
        newline=lf,
    )
    write(
        base / "trips.txt",
        [
            "route_id,service_id,trip_id",
            "R1,WEEKDAY,T1",
            "R_MISSING,WEEKDAY,T2",
            "R1,SVC_MISSING,T3",
        ],
        newline=lf,
    )
    write(
        base / "stop_times.txt",
        [
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence",
            "T1,07:00:00,07:00:00,S1,1",
            "T1,07:05:00,07:05:00,S1,1",
            "T1,06:50:00,06:50:00,S2,2",
            "T1,07:20:00,07:20:00,S_MISSING,3",
            "T_MISSING,07:00:00,07:00:00,S1,1",
            "T1,not-a-time,07:30:00,S3,4",
        ],
        newline=lf,
    )


def build_sjis() -> None:
    base = ROOT / "mini_feed_sjis"
    core(base)
    write(
        base / "stops.txt",
        [
            "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station,zone_id",
            "ST,サンプル駅,35.681000,139.767000,1,,",
            "S1,サンプル駅前,35.681200,139.767100,0,ST,Z1",
            "S2,市役所前,35.685000,139.770000,0,,Z1",
            "S3,中央病院,35.690000,139.775000,0,,Z2",
        ],
        encoding="cp932",
    )


def main() -> None:
    build_jp4()
    build_jp3()
    build_jp2()
    build_international()
    build_broken()
    build_sjis()

    for directory in sorted(ROOT.iterdir()):
        if not directory.is_dir():
            continue
        names = sorted(p.name for p in directory.iterdir())
        print(f"{directory.name}: {len(names)} ファイル")
        print(f"  {', '.join(names)}")


if __name__ == "__main__":
    main()
