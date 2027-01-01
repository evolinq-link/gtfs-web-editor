"""性能検証（EXPLAIN）用の大きな GTFS ZIP を作る。標準ライブラリだけで動く。

    python ops/perf/build_feed.py /tmp/perf-feed.zip

既定で 停留所 30,000 / 路線 200 / 便 20,000 / 停車時刻 1,000,000 行。
停留所は富山周辺の格子に散らばせる（地図の bbox 絞り込みが意味を持つように）。
"""

from __future__ import annotations

import argparse
import io
import zipfile
from pathlib import Path


def build(dest: Path, *, stops: int, routes: int, stops_per_route: int, trips_per_route: int) -> None:
    out: dict[str, io.StringIO] = {}

    def file(name: str, header: str) -> io.StringIO:
        buf = io.StringIO()
        buf.write(header + "\r\n")
        out[name] = buf
        return buf

    file("agency.txt", "agency_id,agency_name,agency_url,agency_timezone,agency_lang").write(
        "A1,性能交通,https://example.jp/,Asia/Tokyo,ja\r\n"
    )
    file(
        "feed_info.txt",
        "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version",
    ).write("性能交通,https://example.jp/,ja,20260401,20270331,perf\r\n")
    file(
        "calendar.txt",
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date",
    ).write(
        "WD,1,1,1,1,1,0,0,20260401,20270331\r\nHD,0,0,0,0,0,1,1,20260401,20270331\r\n"
    )
    file("fare_attributes.txt", "fare_id,price,currency_type,payment_method,transfers").write(
        "F1,200,JPY,0,0\r\n"
    )

    side = int(stops**0.5) + 1
    s = file("stops.txt", "stop_id,stop_name,stop_lat,stop_lon,location_type")
    tr = file("translations.txt", "table_name,field_name,language,translation,record_id")
    for i in range(stops):
        lat = 36.40 + (i // side) * (0.50 / side)
        lon = 136.90 + (i % side) * (0.70 / side)
        s.write(f"S{i},停留所{i},{lat:.6f},{lon:.6f},0\r\n")
        tr.write(f"stops,stop_name,ja-Hrkt,ていりゅうじょ{i},S{i}\r\n")

    r = file("routes.txt", "route_id,agency_id,route_long_name,route_type")
    t = file("trips.txt", "route_id,service_id,trip_id,direction_id")
    st = file("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence")
    for route in range(routes):
        r.write(f"R{route},A1,路線{route},3\r\n")
        # 路線ごとに停留所の並びをずらす（全路線が同じ停留所を通らないように）
        first = (route * 137) % stops
        route_stops = [(first + k * 7) % stops for k in range(stops_per_route)]
        for n in range(trips_per_route):
            trip_id = f"T{route}_{n}"
            t.write(f"R{route},{'WD' if n % 3 else 'HD'},{trip_id},{n % 2}\r\n")
            start = 5 * 3600 + n * 300
            for seq, stop in enumerate(route_stops, start=1):
                secs = start + seq * 120
                hhmmss = f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
                st.write(f"{trip_id},{hhmmss},{hhmmss},S{stop},{seq}\r\n")

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, buf in out.items():
            archive.writestr(name, buf.getvalue().encode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dest", type=Path)
    parser.add_argument("--stops", type=int, default=30_000)
    parser.add_argument("--routes", type=int, default=200)
    parser.add_argument("--stops-per-route", type=int, default=50)
    parser.add_argument("--trips-per-route", type=int, default=100)
    args = parser.parse_args()
    build(
        args.dest,
        stops=args.stops,
        routes=args.routes,
        stops_per_route=args.stops_per_route,
        trips_per_route=args.trips_per_route,
    )
    print(f"wrote {args.dest}")


if __name__ == "__main__":
    main()
