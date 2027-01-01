"""ヘルスチェック。

2 段構えにする。

  GET /api/health/live … 外部依存を見ない。コンテナの healthcheck が使う。
                          ここで DB を見ると、DB 再起動中にアプリコンテナまで
                          unhealthy 判定されて再起動ループに入る。
  GET /api/health       … DB / Redis / Worker / Job の滞留 / バックアップの鮮度 /
                          経路探索エンジンを確認する。
                          運用者と Dashboard が使う。
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx
from fastapi import APIRouter

from app.api.schemas.common import CheckStatus, HealthResponse, LivenessResponse
from app.config import get_settings
from app.db import check_database
from app.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("/live", response_model=LivenessResponse, summary="Liveness")
def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get("", response_model=HealthResponse, summary="依存先を含むヘルスチェック")
def health() -> HealthResponse:
    settings = get_settings()

    checks: dict[str, CheckStatus] = {
        "database": _check_database(),
        "redis": _check_redis(),
        "worker": _check_worker(),
        "job_queue": _check_job_queue(),
        "backup": _check_backup(),
        "routing_engine": _check_routing_engine(),
    }

    # 必須依存だけを status に反映する。
    # 経路探索は任意機能、Worker は非同期ジョブ用で HTTP API 自体は動くため、
    # ここでは必須に含めない（degraded として可視化する）。
    required = ("database",)
    status = "ok" if all(checks[name] == "ok" for name in required) else "degraded"

    # 任意依存が落ちている場合も degraded にはする（ok と区別できるようにする）
    if status == "ok" and any(value == "error" for value in checks.values()):
        status = "degraded"

    return HealthResponse(
        status=status,
        version=settings.app_version,
        commit=settings.app_commit,
        app_env=settings.app_env,
        checks=checks,
    )


# -----------------------------------------------------------------------------
def _check_database() -> CheckStatus:
    try:
        check_database()
    except Exception as exc:
        logger.warning("database health check failed: %s", type(exc).__name__)
        return "error"
    return "ok"


def _check_redis() -> CheckStatus:
    try:
        import redis

        client = redis.Redis.from_url(
            get_settings().redis_url, socket_connect_timeout=2, socket_timeout=2
        )
        try:
            client.ping()
        finally:
            client.close()
    except Exception as exc:
        logger.warning("redis health check failed: %s", type(exc).__name__)
        return "error"
    return "ok"


def _check_worker() -> CheckStatus:
    """Celery Worker が 1 つ以上応答するか。"""
    try:
        from app.jobs.celery_app import celery_app

        replies = celery_app.control.ping(timeout=1.5)
    except Exception as exc:
        logger.warning("worker health check failed: %s", type(exc).__name__)
        return "error"
    return "ok" if replies else "error"


def _check_job_queue() -> CheckStatus:
    """queued のまま取り出されない Job が無いか。

    Worker プロセスが ping に応答していても、キューを処理できていないことが
    ある（接続先の取り違え・詰まり）。結果側の滞留で判定する。DB に繋がらない
    場合は `database` 側が error を出すので、ここでは unknown にとどめる。
    """
    from datetime import timedelta

    from app.db import session_scope
    from app.services import job_service

    try:
        with session_scope() as session:
            stalled = job_service.oldest_stalled_queued(
                session,
                older_than=timedelta(minutes=get_settings().job_queue_stall_minutes),
            )
            if stalled is None:
                return "ok"
            logger.warning(
                "job queue stalled",
                extra={
                    "extra_fields": {
                        "job_id": stalled.id,
                        "type": stalled.type,
                        "queued_at": stalled.queued_at.isoformat(),
                    }
                },
            )
            return "error"
    except Exception as exc:
        logger.warning("job queue health check failed: %s", type(exc).__name__)
        return "unknown"


# ops/backup/pg_dump.sh が外部転送まで成功したときに書く（中身は UNIX 秒）。
BACKUP_MARKER = ".backup-last-success"


def _check_backup() -> CheckStatus:
    """最後に成功したバックアップが古すぎないか。

    夜間の cron が失敗しても、ログに残るだけで誰も気づけなかった。ここで
    degraded にすれば、既存の外形監視（`"status":"ok"` のキーワード監視）が
    そのまま通知する。印が無い・読めない場合も「成功が確認できない」として error。
    """
    settings = get_settings()
    if settings.backup_max_age_hours <= 0:
        return "not_configured"

    marker = Path(settings.file_store_path) / BACKUP_MARKER
    try:
        finished_at = int(marker.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        logger.warning("backup marker missing or unreadable")
        return "error"

    age_hours = (time.time() - finished_at) / 3600
    if age_hours > settings.backup_max_age_hours:
        logger.warning(
            "last successful backup is too old",
            extra={"extra_fields": {"age_hours": round(age_hours, 1)}},
        )
        return "error"
    return "ok"


def _check_routing_engine() -> CheckStatus:
    """経路探索エンジンの到達性。

    未構成は正常な状態である（設計書 H-1）。`error` と区別する。
    """
    settings = get_settings()
    if not settings.routing_configured:
        return "not_configured"

    # エンジンごとに health パスが違うため、ここでは Adapter が公開する
    # ヘルスパスを使う。M7 で RoutingAdapter に移す。
    health_path = {
        "valhalla": "/status",
        "osrm": "/nearest/v1/driving/0,0",
        "graphhopper": "/health",
    }.get(settings.routing_engine, "/")

    url = settings.routing_base_url.rstrip("/") + health_path
    try:
        response = httpx.get(url, timeout=3.0)
    except Exception as exc:
        logger.warning("routing engine unreachable: %s", type(exc).__name__)
        return "error"
    # OSRM の nearest は座標次第で 4xx を返すが、応答していれば到達性はある
    return "ok" if response.status_code < 500 else "error"
