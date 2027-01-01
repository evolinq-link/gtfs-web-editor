"""データの入った以前の版の DB を `upgrade head` できること（受入条件 AC-03）。

CI の `alembic upgrade head` は空の DB にしか当てない。列の追加や値の移し替えは
行があるときにだけ失敗する（NOT NULL・CHECK 制約・型変換）ので、ここでは古い版の
DB に行を入れてから最新へ上げ、行が残り、値が正しく移ることを確かめる。

0011 から始めるのは、既存行を書き換える Migration（0012 / 0015 / 0027 / 0028）を
すべて通すため。行は当時の列だけを使って SQL で入れる（今のモデルは使えない）。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, func, select, table, text
from sqlalchemy.pool import NullPool

from app.config import get_settings
from tests.conftest import _maintenance_url, _test_database_url, requires_db

pytestmark = requires_db

OLD_REVISION = "0011"

OLD_DATA = """
INSERT INTO users (username, email, password_hash, role)
VALUES ('old-admin', 'old-admin@example.com', 'x', 'admin'),
       ('old-viewer', 'old-viewer@example.com', 'x', 'viewer');
INSERT INTO projects (name, created_by) SELECT '旧事業者', id FROM users WHERE role = 'admin';
INSERT INTO datasets (project_id, name, source_type, status, export_target_spec)
SELECT id, '旧データ', 'upload', 'ready', 'as_imported' FROM projects;

INSERT INTO agency (dataset_id, agency_id, agency_name, agency_url, agency_timezone, extra_fields)
SELECT id, v.agency_id, 'バス', 'https://example.com', 'Asia/Tokyo', v.extra::jsonb
  FROM datasets, (VALUES ('A1', '{"cemv_support": "1", "memo": "残す"}'),
                         ('A2', '{"cemv_support": "9"}')) AS v (agency_id, extra);
INSERT INTO routes (dataset_id, route_id, route_type, agency_pk)
SELECT dataset_id, 'R1', 3, pk FROM agency WHERE agency_id = 'A1';
INSERT INTO services (dataset_id, service_id, source)
SELECT id, 'WEEKDAY', 'calendar' FROM datasets;
INSERT INTO shapes (dataset_id, shape_id, point_count) SELECT id, 'SHP1', 2 FROM datasets;
INSERT INTO shape_points (shape_pk, shape_pt_sequence, shape_pt_lat, shape_pt_lon)
SELECT pk, n, 36.7 + n * 0.001, 137.2 FROM shapes, generate_series(1, 2) AS n;
INSERT INTO trips (dataset_id, trip_id, route_pk, service_pk, shape_pk, extra_fields)
SELECT r.dataset_id, v.trip_id, r.pk, s.pk, sh.pk, v.extra::jsonb
  FROM routes r, services s, shapes sh,
       (VALUES ('T1', '{"safe_duration_factor": "1.5", "memo": "残す"}'),
               ('T2', '{"safe_duration_factor": "不明"}')) AS v (trip_id, extra);
INSERT INTO stops (dataset_id, stop_id, stop_name, stop_lat, stop_lon, extra_fields)
SELECT id, v.stop_id, v.stop_name, 36.7, 137.2, v.extra::jsonb
  FROM datasets, (VALUES ('S1', '駅前', '{"stop_access": " 1 ", "memo": "残す"}'),
                         ('S2', '市役所', '{"stop_access": "7"}'),
                         ('S3', '病院', '{}')) AS v (stop_id, stop_name, extra);
INSERT INTO stop_times (trip_pk, stop_sequence, stop_pk, arrival_time, departure_time)
SELECT t.pk, row_number() OVER (PARTITION BY t.pk ORDER BY s.stop_id), s.pk, 91800, 91800
  FROM trips t, stops s;
INSERT INTO translations (dataset_id, table_name, field_name, language, translation, field_value)
SELECT id, 'stops', 'stop_name', 'ja-Hrkt', 'えきまえ', '駅前' FROM datasets;
INSERT INTO jobs (type, status, dataset_id, project_id)
SELECT 'IMPORT_ZIP', 'completed', id, project_id FROM datasets;
INSERT INTO audit_logs (action, user_id, dataset_id, project_id, summary)
SELECT 'IMPORT', u.id, d.id, d.project_id, '旧データの取り込み'
  FROM users u, datasets d WHERE u.role = 'admin';
"""

TABLES = (
    "users",
    "projects",
    "datasets",
    "agency",
    "routes",
    "services",
    "shapes",
    "shape_points",
    "trips",
    "stops",
    "stop_times",
    "translations",
    "jobs",
    "audit_logs",
)


@pytest.fixture
def old_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """この試験だけの空の DB。他のテストが使う DB には触れない。"""
    parts = urlsplit(_test_database_url())
    name = f"{parts.path.lstrip('/')}_migration"
    assert all(char.isalnum() or char == "_" for char in name)
    url = urlunsplit(parts._replace(path=f"/{name}"))

    admin = create_engine(_maintenance_url(), isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    # Alembic の env.py は get_settings().database_url を読む
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        yield url
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _counts(connection: Connection) -> dict[str, int]:
    return {
        name: connection.execute(select(func.count()).select_from(table(name))).scalar_one()
        for name in TABLES
    }


def _rows(connection: Connection, sql: str) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in connection.execute(text(sql))]


def test_database_with_data_upgrades_from_an_old_revision(old_database: str) -> None:
    config = Config("alembic.ini")
    command.upgrade(config, OLD_REVISION)

    engine = create_engine(old_database, poolclass=NullPool)
    with engine.begin() as connection:
        connection.exec_driver_sql(OLD_DATA)
        before = _counts(connection)
    assert all(before.values()), f"行の無い表があると確かめたことにならない: {before}"

    command.upgrade(config, "head")

    with engine.connect() as connection:
        assert _counts(connection) == before

        # 0012: 既存の利用者は、それまでどおり全 Project を見られる
        assert _rows(connection, "SELECT DISTINCT is_system_admin FROM users") == [(True,)]
        # 0015: 既存の Project は、使えていた機能を失わない
        assert _rows(connection, "SELECT plan FROM projects") == [("basic",)]

        # 0027 / 0028: 読める値は列へ移し、読めない値と無関係な値はそのまま残す
        assert _rows(
            connection, "SELECT agency_id, cemv_support, extra_fields FROM agency ORDER BY 1"
        ) == [("A1", 1, {"memo": "残す"}), ("A2", None, {"cemv_support": "9"})]
        assert _rows(
            connection, "SELECT stop_id, stop_access, extra_fields FROM stops ORDER BY 1"
        ) == [("S1", 1, {"memo": "残す"}), ("S2", None, {"stop_access": "7"}), ("S3", None, {})]
        assert _rows(
            connection, "SELECT trip_id, safe_duration_factor, extra_fields FROM trips ORDER BY 1"
        ) == [("T1", 1.5, {"memo": "残す"}), ("T2", None, {"safe_duration_factor": "不明"})]

        # 触れていない値（24 時間を超える時刻と日本語）も変わらない
        assert _rows(connection, "SELECT DISTINCT arrival_time FROM stop_times") == [(91800,)]
        assert _rows(connection, "SELECT translation, field_value FROM translations") == [
            ("えきまえ", "駅前")
        ]
    engine.dispose()

    # モデルとの差分が無い（差分があれば例外になる）
    command.check(config)
