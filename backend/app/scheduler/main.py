"""GTFS Realtime 取得スケジューラ。

役割（設計書 B-1）: `realtime_feeds` テーブルを定期的に読み、Feed 毎に異なる
`polling_interval_sec` に従って取得ジョブを Celery へ積む。Celery Beat を使わない
のは、ポーリング間隔が DB で可変管理されるためである。

M0 時点の実装範囲:
  - プロセスとして常駐し、DB 到達性を定期確認して heartbeat を書く
  - Feed の登録・ポーリング投入は M9 で有効化する（`realtime_feeds` テーブルが
    M2 のマイグレーションで作られるまで参照できない）

heartbeat ファイルを書くのは、このプロセスがポートを開かないため HTTP では
healthcheck できないからである。
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from pathlib import Path
from types import FrameType

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import Settings, get_settings
from app.db import check_database, dispose_engine
from app.errors import ServiceUnavailableError
from app.logging import configure_logging, get_logger

logger = get_logger(__name__)

HEARTBEAT_PATH = Path("/tmp/rt-scheduler.heartbeat")  # noqa: S108 - コンテナ内の固定パス
HEARTBEAT_INTERVAL_SECONDS = 10

_shutdown = threading.Event()


def write_heartbeat() -> None:
    """生存の刻印。healthcheck が mtime を見る。"""
    HEARTBEAT_PATH.write_text(str(int(time.time())), encoding="utf-8")


def tick() -> None:
    """定期処理の本体。いまは実行期限の切れた Job の回収（`job_lease.recover_expired`）。

    GTFS-RT の取得（Feed ごとの間隔で `RT_POLL` を積む）は M9 で足す（設計書 J-2）。
    """
    try:
        check_database()
    except Exception as exc:
        # DB が落ちていてもプロセスは死なせない。復帰したら次の tick で回復する。
        logger.warning("scheduler cannot reach database: %s", type(exc).__name__)
        return

    from app.services.job_lease import recover_expired

    try:
        recover_expired()
    except ServiceUnavailableError:
        # **バックアップ中は回収を見送るのが正しい動作であり、障害ではない。** 夜間
        # バックアップが保守ロックを持つ間（毎晩 03:30 に数十秒）、例外の詳細付きの
        # ERROR を出すと本物の障害と見分けがつかなくなる。次の tick で回収する。
        logger.info("job recovery skipped: backup in progress; will retry")
    except Exception:
        logger.exception("job recovery failed; will retry")
    write_heartbeat()


def check_feed_expiry() -> None:
    """期限切れが近い Dataset へ警告メールを送る（日次）。

    `tick()` とは独立したジョブにしているのは、間隔が全く違う（秒 vs 日）ため、
    同じ関数に混ぜると `tick()` の本来の意図（RT ポーリング投入の高頻度確認）
    が読みにくくなるため。
    """
    from app.db import session_scope
    from app.services import feed_expiry_service

    try:
        with session_scope() as session:
            sent = feed_expiry_service.send_expiry_warnings(session)
        if sent:
            logger.info("feed expiry warnings sent", extra={"extra_fields": {"count": sent}})
    except Exception:
        # DB/SMTP が一時的に落ちていてもプロセスは死なせない。次回のチェックで再試行する。
        logger.exception("feed expiry check failed; will retry next run")


def _handle_signal(signum: int, _frame: FrameType | None) -> None:
    logger.info("received signal %s, shutting down", signal.Signals(signum).name)
    _shutdown.set()


def build_scheduler(settings: Settings) -> BackgroundScheduler:
    """ジョブを登録したスケジューラ（未開始）。登録内容をテストで確かめるため分ける。"""
    scheduler = BackgroundScheduler(timezone=settings.tz)
    scheduler.add_job(
        tick,
        "interval",
        seconds=settings.realtime_scheduler_tick_seconds,
        id="rt_scheduler_tick",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        check_feed_expiry,
        "cron",
        hour=settings.feed_expiry_check_hour,
        minute=0,
        id="feed_expiry_check",
        max_instances=1,
        coalesce=True,
    )
    return scheduler


def main() -> int:
    settings = get_settings()
    configure_logging(level=settings.log_level, fmt=settings.log_format)

    logger.info(
        "rt-scheduler starting",
        extra={
            "extra_fields": {
                "tick_seconds": settings.realtime_scheduler_tick_seconds,
                "feed_polling": "disabled (M9 で有効化)",
                "feed_expiry_check_hour": settings.feed_expiry_check_hour,
            }
        },
    )

    # 起動直後に 1 回書く。start_period 中に healthcheck が走っても落ちないように。
    write_heartbeat()

    scheduler = build_scheduler(settings)
    scheduler.start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        while not _shutdown.is_set():
            _shutdown.wait(timeout=1.0)
    finally:
        scheduler.shutdown(wait=True)
        dispose_engine()
        logger.info("rt-scheduler stopped")

    return 0


if __name__ == "__main__":
    sys.exit(main())
