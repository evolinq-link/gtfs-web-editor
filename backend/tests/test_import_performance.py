"""取り込み性能の受入条件（要件36 / 設計書 G-1）。

**stop_times 100万行を 60 秒以内に取り込むこと。**

数百万行になるのは現実の想定であり（要件36）、ここが破れると大規模事業者の
フィードが実質扱えなくなる。行ごとの INSERT へ退行した場合に必ず失敗する
テストとして置いてある。

既定では実行しない（数十秒かかる）。実行するには:

    docker compose exec backend pytest -m perf -s
"""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from tests.conftest import requires_db
from tests.factories import make_project

pytestmark = [requires_db, pytest.mark.perf]

TRIPS = 2_000
STOPS_PER_TRIP = 500
STOP_COUNT = 500

TARGET_ROWS = TRIPS * STOPS_PER_TRIP
TIME_LIMIT_SECONDS = 60.0


def _stops() -> str:
    lines = ["stop_id,stop_name,stop_lat,stop_lon,zone_id"]
    lines += [
        f"S{i},停留所{i},{35.0 + i * 0.001:.6f},{139.0 + i * 0.001:.6f},Z{i}"
        for i in range(STOP_COUNT)
    ]
    return "\r\n".join(lines) + "\r\n"


def _trips() -> str:
    lines = ["route_id,service_id,trip_id,trip_headsign,direction_id"]
    lines += [f"R1,SV1,T{t},行き先{t % 10},{t % 2}" for t in range(TRIPS)]
    return "\r\n".join(lines) + "\r\n"


def _stop_times() -> str:
    lines = ["trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type"]
    for t in range(TRIPS):
        base = 5 * 3600 + (t % 200) * 120
        for s in range(STOPS_PER_TRIP):
            hh, rem = divmod(base + s * 60, 3600)
            mm, ss = divmod(rem, 60)
            clock = f"{hh:02d}:{mm:02d}:{ss:02d}"
            lines.append(f"T{t},{clock},{clock},S{s % STOP_COUNT},{s + 1},0,0")
    return "\r\n".join(lines) + "\r\n"


def build_large_feed(destination: Path) -> Path:
    files = {
        "agency.txt": (
            "agency_id,agency_name,agency_url,agency_timezone,agency_lang\r\n"
            "A1,大量交通,https://example.jp,Asia/Tokyo,ja\r\n"
        ),
        "stops.txt": _stops(),
        "routes.txt": (
            "route_id,agency_id,route_short_name,route_long_name,route_type\r\nR1,A1,1,幹線,3\r\n"
        ),
        "trips.txt": _trips(),
        "stop_times.txt": _stop_times(),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            "start_date,end_date\r\nSV1,1,1,1,1,1,0,0,20260401,20260930\r\n"
        ),
        "feed_info.txt": (
            "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,"
            "feed_end_date,feed_version\r\n"
            "大量交通,https://example.jp,ja,20260401,20260930,1.0\r\n"
        ),
        "translations.txt": (
            "table_name,field_name,language,translation,record_id\r\n"
            "stops,stop_name,ja-Hrkt,テイリュウジョ0,S0\r\n"
        ),
        "fare_attributes.txt": (
            "fare_id,price,currency_type,payment_method,transfers\r\nF1,220,JPY,0,0\r\n"
        ),
    }

    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body.encode("utf-8"))
    return destination


@pytest.fixture
def compacted_tables(engine: Engine) -> None:
    """計測の**前に**大きいテーブルを VACUUM FULL して条件を揃える。

    テストはトランザクションをロールバックするため論理的には何も残らないが、
    **COPY で書いたページは物理的に残る**（VACUUM されるまで再利用されない）。
    その結果、2 回目以降の実行は 100MB 超に育ったテーブルへ書き込むことになり、
    同じコードでも実測で 1.5 倍近く遅くなる。計測値が実行回数に依存しては
    受入条件の判定にならないため、毎回ここから始める。

    **後片付けではなく前処理にしてある。** 後処理にすると、テスト側の
    トランザクションがまだ `stop_times` のロックを持っているため
    VACUUM FULL が待たされ、互いに待ち合って進まなくなる。
    """
    # VACUUM はトランザクション内で実行できないため AUTOCOMMIT で繋ぐ
    with engine.execution_options(isolation_level="AUTOCOMMIT").connect() as connection:
        # 何かがロックを持っていたら待たずに諦める（テストを止めない）
        connection.execute(text("SET lock_timeout = '5s'"))
        for table in ("stop_times", "trips", "stops"):
            try:
                connection.execute(text(f"VACUUM (FULL, ANALYZE) {table}"))
            except OperationalError:
                pytest.skip(f"{table} がロックされているため計測条件を揃えられません。")


def test_one_million_stop_times_within_time_limit(
    compacted_tables: None, db_session: Session, tmp_path: Path
) -> None:
    project = make_project(db_session, name="性能検証")
    db_session.add(project)
    db_session.flush()
    dataset = Dataset(project_id=project.id, name="large", source_type="upload", status="created")
    db_session.add(dataset)
    db_session.flush()

    build_start = time.monotonic()
    zip_path = build_large_feed(tmp_path / "large.zip")
    build_seconds = time.monotonic() - build_start

    started = time.monotonic()
    with SafeZipArchive(zip_path, max_total_size=1_000_000_000) as archive:
        importer = GtfsImporter(
            db_session,
            dataset_id=dataset.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        )
        result = importer.run()
    db_session.flush()
    elapsed = time.monotonic() - started

    stored = db_session.execute(
        text(
            "SELECT count(*) FROM stop_times st JOIN trips t ON t.pk = st.trip_pk "
            "WHERE t.dataset_id = :ds"
        ),
        {"ds": dataset.id},
    ).scalar_one()

    rows_per_second = TARGET_ROWS / elapsed
    print(
        f"\nfixture 生成 {build_seconds:.1f}s / 取り込み {elapsed:.1f}s "
        f"({rows_per_second:,.0f} 行/秒) / stop_times {stored:,} 行"
    )

    assert result.row_counts["stop_times"] == TARGET_ROWS
    assert stored == TARGET_ROWS
    assert elapsed < TIME_LIMIT_SECONDS, (
        f"stop_times {TARGET_ROWS:,} 行の取り込みに {elapsed:.1f} 秒かかりました"
        f"（上限 {TIME_LIMIT_SECONDS:.0f} 秒）。行ごとの INSERT へ退行していないか"
        "確認してください（COPY を使うこと / 設計書 G-1）。"
    )
