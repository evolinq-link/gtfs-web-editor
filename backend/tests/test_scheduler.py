"""rt-scheduler（`app/scheduler/main.py`）のテスト。

プロセスは起動しない。ジョブの登録内容と、各ジョブが依存先の障害で
プロセスごと落ちないこと（`restart` に頼らず次回に回復すること）を確かめる。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.config import get_settings
from app.scheduler import main as scheduler_main
from app.services import feed_expiry_service, job_lease


def _jobs_by_id(settings_update: dict[str, object]) -> dict[str, object]:
    settings = get_settings().model_copy(update=settings_update)
    scheduler = scheduler_main.build_scheduler(settings)
    return {job.id: job for job in scheduler.get_jobs()}


def test_registers_tick_and_daily_expiry_check() -> None:
    jobs = _jobs_by_id({"realtime_scheduler_tick_seconds": 7, "feed_expiry_check_hour": 6})

    assert set(jobs) == {"rt_scheduler_tick", "feed_expiry_check"}

    tick = jobs["rt_scheduler_tick"]
    assert tick.func is scheduler_main.tick
    assert tick.trigger.interval == timedelta(seconds=7)

    expiry = jobs["feed_expiry_check"]
    assert expiry.func is scheduler_main.check_feed_expiry
    for job in (tick, expiry):
        assert job.max_instances == 1
        assert job.coalesce is True


def test_expiry_check_fires_once_a_day_at_configured_local_hour() -> None:
    tz = ZoneInfo(get_settings().tz)
    trigger = _jobs_by_id({"feed_expiry_check_hour": 9})["feed_expiry_check"].trigger

    before = datetime(2026, 10, 6, 8, 59, tzinfo=tz)
    first = trigger.get_next_fire_time(None, before)
    second = trigger.get_next_fire_time(first, first + timedelta(seconds=1))

    assert first == datetime(2026, 10, 6, 9, 0, tzinfo=tz)
    assert second == datetime(2026, 10, 7, 9, 0, tzinfo=tz)


@pytest.fixture
def fake_session(monkeypatch: pytest.MonkeyPatch) -> object:
    sentinel = object()

    @contextlib.contextmanager
    def scope() -> Iterator[object]:
        yield sentinel

    monkeypatch.setattr("app.db.session_scope", scope)
    return sentinel


def test_check_feed_expiry_runs_service_with_a_session(
    monkeypatch: pytest.MonkeyPatch, fake_session: object
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(
        feed_expiry_service, "send_expiry_warnings", lambda session: calls.append(session) or 2
    )

    scheduler_main.check_feed_expiry()

    assert calls == [fake_session]


def test_check_feed_expiry_failure_does_not_escape(
    monkeypatch: pytest.MonkeyPatch, fake_session: object
) -> None:
    """例外が漏れると APScheduler 側でジョブが失敗扱いになるだけだが、
    DB/SMTP の一時障害で翌日以降まで止まらないことをここで保証する。"""

    def boom(session: object) -> int:
        raise RuntimeError("smtp down")

    monkeypatch.setattr(feed_expiry_service, "send_expiry_warnings", boom)

    scheduler_main.check_feed_expiry()  # 例外を送出しない


def test_tick_recovers_jobs_and_writes_heartbeat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    heartbeat = tmp_path / "heartbeat"
    calls: list[str] = []
    monkeypatch.setattr(scheduler_main, "HEARTBEAT_PATH", heartbeat)
    monkeypatch.setattr(scheduler_main, "check_database", lambda: None)
    monkeypatch.setattr(job_lease, "recover_expired", lambda: calls.append("recover"))

    scheduler_main.tick()

    assert calls == ["recover"]
    assert heartbeat.exists()


def test_tick_skips_work_while_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """DB 停止中は回収を試みず、heartbeat も更新しない（healthcheck で検知させる）。"""
    heartbeat = tmp_path / "heartbeat"
    calls: list[str] = []

    def unreachable() -> None:
        raise ConnectionError("db down")

    monkeypatch.setattr(scheduler_main, "HEARTBEAT_PATH", heartbeat)
    monkeypatch.setattr(scheduler_main, "check_database", unreachable)
    monkeypatch.setattr(job_lease, "recover_expired", lambda: calls.append("recover"))

    scheduler_main.tick()

    assert calls == []
    assert not heartbeat.exists()


def test_tick_still_writes_heartbeat_when_recovery_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    heartbeat = tmp_path / "heartbeat"

    def broken() -> None:
        raise RuntimeError("recovery bug")

    monkeypatch.setattr(scheduler_main, "HEARTBEAT_PATH", heartbeat)
    monkeypatch.setattr(scheduler_main, "check_database", lambda: None)
    monkeypatch.setattr(job_lease, "recover_expired", broken)

    scheduler_main.tick()

    assert heartbeat.exists()


def test_backup_in_progress_is_not_logged_as_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """夜間バックアップが保守ロックを持つ間は回収を見送る。障害ではないので ERROR にしない。

    本番で毎晩 03:30 に「job recovery failed」が例外付きで出ていた（2026-10-09〜11）。
    """
    from app.errors import ServiceUnavailableError

    def busy() -> None:
        raise ServiceUnavailableError("バックアップ中です。")

    monkeypatch.setattr(scheduler_main, "HEARTBEAT_PATH", tmp_path / "heartbeat")
    monkeypatch.setattr(scheduler_main, "check_database", lambda: None)
    monkeypatch.setattr(job_lease, "recover_expired", busy)

    with caplog.at_level("INFO"):
        scheduler_main.tick()

    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    assert any("backup in progress" in record.getMessage() for record in caplog.records)
    assert (tmp_path / "heartbeat").exists()
