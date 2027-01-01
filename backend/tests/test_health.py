"""ヘルスチェックのテスト。"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import requires_db, requires_services


def test_liveness_has_no_external_dependency(client: TestClient) -> None:
    """liveness は DB や Redis が落ちていても 200 を返す。

    これが崩れると、DB 再起動でアプリコンテナまで unhealthy になり
    再起動ループに入る。
    """
    response = client.get("/api/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_returns_all_checks(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routers import health as health_module

    monkeypatch.setattr(health_module, "_check_database", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_redis", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_worker", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_job_queue", lambda: "ok")

    response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body["checks"]) == {
        "database",
        "redis",
        "worker",
        "job_queue",
        "backup",
        "routing_engine",
    }


def test_routing_engine_not_configured_keeps_status_ok(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """経路探索が未構成でも status は ok。

    経路探索は任意機能であり（設計書 H-1）、未構成が原因でデプロイの
    ヘルスチェックが落ちてはいけない（API 設計 11章）。

    **開発環境の .env で経路探索エンジンを構成していても** この検証は
    「未構成」の場合の挙動を見たいので、ここで明示的に未構成へ切り替える。
    """
    from app.api.routers import health as health_module
    from app.config import get_settings

    monkeypatch.setattr(health_module, "_check_database", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_redis", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_worker", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_job_queue", lambda: "ok")
    monkeypatch.setenv("ROUTING_ENGINE", "none")
    get_settings.cache_clear()

    try:
        response = client.get("/api/health")

        assert response.status_code == 200
        body = response.json()
        assert body["checks"]["routing_engine"] == "not_configured"
        assert body["status"] == "ok"
    finally:
        get_settings.cache_clear()


def test_database_failure_makes_status_degraded(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routers import health as health_module

    monkeypatch.setattr(health_module, "_check_database", lambda: "error")
    monkeypatch.setattr(health_module, "_check_redis", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_worker", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_job_queue", lambda: "ok")

    response = client.get("/api/health")

    # 依存先が落ちていても HTTP 自体は 200 で返し、内容で状態を伝える。
    # 500 を返すと監視側が「アプリが死んだ」と「DB が死んだ」を区別できない。
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"


def test_request_id_header_is_always_present(client: TestClient) -> None:
    """全応答に X-Request-ID が付く（要件39）。"""
    response = client.get("/api/health/live")

    request_id = response.headers.get("X-Request-ID")
    assert request_id is not None
    assert len(request_id) == 26


def test_client_supplied_request_id_is_ignored(client: TestClient) -> None:
    """クライアントの X-Request-ID は信用しない。

    受け入れるとログを汚染したり他リクエストの ID を騙れる。
    """
    response = client.get("/api/health/live", headers={"X-Request-ID": "SPOOFED"})

    assert response.headers["X-Request-ID"] != "SPOOFED"


@requires_services
def test_health_with_real_services(client: TestClient) -> None:
    """実際の PostgreSQL / Redis に対して通ること。"""
    response = client.get("/api/health")

    assert response.status_code == 200
    checks = response.json()["checks"]
    assert checks["database"] == "ok"
    assert checks["redis"] == "ok"


def test_stalled_job_queue_makes_status_degraded(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worker が ping に応えていても、キューが捌けていなければ degraded。

    外形監視（`"status":"ok"` のキーワード監視）が拾えるのはこの経路だけ。
    """
    from app.api.routers import health as health_module

    monkeypatch.setattr(health_module, "_check_database", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_redis", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_worker", lambda: "ok")
    monkeypatch.setattr(health_module, "_check_job_queue", lambda: "error")

    body = client.get("/api/health").json()

    assert body["checks"]["job_queue"] == "error"
    assert body["status"] == "degraded"


@requires_db
def test_oldest_stalled_queued_only_reports_old_queued_jobs(db_session: Session) -> None:
    from app.models.operations import Job
    from app.services import job_service

    now = job_service._now()
    stalled = Job(type="VALIDATE", status="queued", queued_at=now - timedelta(minutes=45))
    older_stalled = Job(type="EXPORT", status="queued", queued_at=now - timedelta(minutes=90))
    fresh = Job(type="VALIDATE", status="queued", queued_at=now - timedelta(minutes=5))
    old_running = Job(type="VALIDATE", status="running", queued_at=now - timedelta(hours=3))
    db_session.add_all([stalled, older_stalled, fresh, old_running])
    db_session.flush()

    found = job_service.oldest_stalled_queued(db_session, older_than=timedelta(minutes=30))
    assert found is not None
    assert found.id == older_stalled.id

    db_session.delete(stalled)
    db_session.delete(older_stalled)
    db_session.flush()
    assert job_service.oldest_stalled_queued(db_session, older_than=timedelta(minutes=30)) is None


def test_health_reports_the_deployed_commit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """デプロイ後に「本番で動いているのはどのコミットか」を外から確かめる手段。"""
    from app.api.routers import health as health_module
    from app.config import get_settings

    for name in ("_check_database", "_check_redis", "_check_worker", "_check_job_queue"):
        monkeypatch.setattr(health_module, name, lambda: "ok")
    monkeypatch.setenv("APP_COMMIT", "0123abcd")
    get_settings.cache_clear()
    try:
        assert client.get("/api/health").json()["commit"] == "0123abcd"
    finally:
        get_settings.cache_clear()


# -----------------------------------------------------------------------------
# バックアップの鮮度
# -----------------------------------------------------------------------------
@pytest.fixture
def backup_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    from app.config import get_settings

    monkeypatch.setenv("FILE_STORE_PATH", str(tmp_path))
    monkeypatch.setenv("BACKUP_MAX_AGE_HOURS", "26")
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _write_marker(store: Path, *, hours_ago: float) -> None:
    import time

    from app.api.routers.health import BACKUP_MARKER

    (store / BACKUP_MARKER).write_text(str(int(time.time() - hours_ago * 3600)))


def test_backup_check_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routers import health as health_module
    from app.config import get_settings

    monkeypatch.delenv("BACKUP_MAX_AGE_HOURS", raising=False)
    get_settings.cache_clear()
    try:
        assert health_module._check_backup() == "not_configured"
    finally:
        get_settings.cache_clear()


def test_recent_backup_is_ok(backup_settings: Path) -> None:
    from app.api.routers import health as health_module

    _write_marker(backup_settings, hours_ago=3)
    assert health_module._check_backup() == "ok"


def test_stale_backup_is_error(backup_settings: Path) -> None:
    from app.api.routers import health as health_module

    _write_marker(backup_settings, hours_ago=27)
    assert health_module._check_backup() == "error"


def test_missing_or_garbled_marker_is_error(backup_settings: Path) -> None:
    """成功の記録が無いのは「成功が確認できない」= 気づくべき状態。"""
    from app.api.routers import health as health_module
    from app.api.routers.health import BACKUP_MARKER

    assert health_module._check_backup() == "error"
    (backup_settings / BACKUP_MARKER).write_text("not-a-timestamp")
    assert health_module._check_backup() == "error"


def test_stale_backup_degrades_health(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routers import health as health_module

    for name in ("_check_database", "_check_redis", "_check_worker", "_check_job_queue"):
        monkeypatch.setattr(health_module, name, lambda: "ok")
    monkeypatch.setattr(health_module, "_check_backup", lambda: "error")

    body = client.get("/api/health").json()
    assert body["checks"]["backup"] == "error"
    assert body["status"] == "degraded"
